/**
 * The five model-facing SSH tools.
 *
 * Every tool resolves a **session-scoped mount** first (`sessions.js`), and
 * every tool that can change a remote machine honours the mount's `approval`
 * flag through the `tools/pre-execute` seam: the body only forwards
 * `approved: true` after the host's approval service allowed the call, and P
 * re-checks the flag itself.
 *
 * @module @dsh-mu/dsh-ssh/tools
 */
import fsp from 'node:fs/promises'
import path from 'node:path'
import { defineTool } from '@deepseek-ai/dsh-tools'
import {
  CAP_EXEC, CAP_TERMINAL, CAP_TRANSFER, EXEC_DEFAULT_TIMEOUT_MS, EXEC_MAX_TIMEOUT_MS,
  FILE_MAX_BYTES, GATE_HINT, GATE_MESSAGE, MAX_COMMAND_BYTES, MOUNT_ROUTES, TERMINAL_WAIT_MAX_MS,
  TOOL_NAMES,
} from './protocol.js'
import { ExtensionError, asExtensionError } from './errors.js'
import { listMounts, requireMount } from './sessions.js'
import { isFullAccess } from './permissions.js'

const TEXT_OUTPUT = {
  schema: { type: 'string' },
  render: (_args, value) => [{ type: 'text', text: String(value) }],
}

const GATED = new Set([TOOL_NAMES.exec, TOOL_NAMES.terminal, TOOL_NAMES.upload, TOOL_NAMES.download])

const CAPABILITY_BY_TOOL = {
  [TOOL_NAMES.exec]: CAP_EXEC,
  [TOOL_NAMES.terminal]: CAP_TERMINAL,
  [TOOL_NAMES.upload]: CAP_TRANSFER,
  [TOOL_NAMES.download]: CAP_TRANSFER,
}

function json(value) {
  return JSON.stringify(value, null, 2)
}

function readObject(raw) {
  return raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {}
}

function readString(value, name, maxLength, { required = true, allowEmpty = false } = {}) {
  if (value === undefined || value === null) {
    if (required) throw new ExtensionError('bad_argument', `缺少参数 ${name}`, `补上 ${name} 再试。`)
    return ''
  }
  const text = typeof value === 'string' ? value : String(value)
  if (!allowEmpty && text.length === 0) {
    throw new ExtensionError('bad_argument', `参数 ${name} 不能为空`, `补上 ${name} 再试。`)
  }
  if (text.length > maxLength) {
    throw new ExtensionError('bad_argument', `参数 ${name} 过长`, `上限 ${maxLength} 字符。`)
  }
  return text
}

function readInteger(value, name, { min, max, fallback }) {
  if (value === undefined || value === null) return fallback
  const number = Number(value)
  if (!Number.isFinite(number) || !Number.isInteger(number)) {
    throw new ExtensionError('bad_argument', `参数 ${name} 必须是整数`, `范围 ${min}-${max}。`)
  }
  if (number < min || number > max) {
    throw new ExtensionError('bad_argument', `参数 ${name} 超出范围`, `范围 ${min}-${max}。`)
  }
  return number
}

function requireSession(exec) {
  const sessionId = exec?.agent?.session?.id
  if (!sessionId) {
    throw new ExtensionError('no_session', 'SSH 工具只能在一个 DSH 会话里使用',
      '先打开或恢复一个会话，再让模型调用它。')
  }
  return String(sessionId)
}

function sessionCwd(exec) {
  const cwd = exec?.agent?.session?.header?.cwd
  return typeof cwd === 'string' && cwd ? cwd : process.cwd()
}

function resolveLocal(cwd, value) {
  return path.isAbsolute(value) ? value : path.resolve(cwd, value)
}

function translate(error) {
  throw asExtensionError(error)
}

async function callMount(runtime, mount, route, body, exec, timeoutMs) {
  try {
    return await runtime.broker.call('POST', route, {
      ...body,
      session: requireSession(exec),
      approved: mount.approval === true,
    }, { timeoutMs, signal: exec.signal })
  } catch (error) {
    translate(error)
  }
}

function tool(name, description, parameters, execute) {
  return defineTool({ name, description, parameters, output: TEXT_OUTPUT, execute })
}

// -------------------------------------------------------------------- tools
function listTool(runtime) {
  return tool(
    TOOL_NAMES.list,
    'List the SSH resources mounted into this DSH conversation, with their capabilities and whether each command needs human approval. It never reveals addresses, ports, usernames or credentials. Mounting happens only in the user\'s 「远端」 panel.',
    {},
    async (_raw, exec) => {
      const sessionId = requireSession(exec)
      let rows
      try {
        rows = await listMounts(runtime, sessionId)
      } catch (error) {
        translate(error)
      }
      const mounts = rows.map(row => ({
        mount: row.mount,
        resource: row.resource,
        label: row.label ?? row.resource,
        caps: Array.isArray(row.caps) ? row.caps : [],
        approval: row.approval === true,
        inherited: row.inherited === true,
        ...(row.inherited === true && row.inherited_from ? { inherited_from: row.inherited_from } : {}),
        expires_in: row.expires_in ?? null,
      }))
      if (mounts.length === 0) {
        return json({ session: sessionId, mounts, note: GATE_MESSAGE, hint: GATE_HINT })
      }
      return json({ session: sessionId, mounts })
    },
  )
}

function execTool(runtime) {
  return tool(
    TOOL_NAMES.exec,
    'Run one non-interactive command on an SSH resource mounted into this conversation. Returns stdout, stderr and the exit code. Use mu_ssh_terminal for interactive programs, and mu_ssh_upload/mu_ssh_download for files.',
    {
      resource: { type: 'string', description: 'Mounted resource name. Omit when exactly one resource is mounted.' },
      command: { type: 'string', required: true, description: 'Command to execute on the remote host.' },
      timeoutMs: { type: 'integer', description: `Timeout in milliseconds (1000-${EXEC_MAX_TIMEOUT_MS}, default ${EXEC_DEFAULT_TIMEOUT_MS}).` },
      cwd: { type: 'string', description: 'Optional remote working directory to run in.' },
    },
    async (raw, exec) => {
      const args = readObject(raw)
      const sessionId = requireSession(exec)
      const mount = await requireMount(runtime, {
        sessionId, args, capability: CAP_EXEC,
      })
      const command = readString(args.command, 'command', MAX_COMMAND_BYTES)
      const timeoutMs = readInteger(args.timeoutMs, 'timeoutMs', {
        min: 1000, max: EXEC_MAX_TIMEOUT_MS, fallback: EXEC_DEFAULT_TIMEOUT_MS,
      })
      const cwd = readString(args.cwd, 'cwd', 4096, { required: false })
      const result = await callMount(runtime, mount, MOUNT_ROUTES.exec(mount.mount), {
        command,
        timeout_ms: timeoutMs,
        ...(cwd ? { cwd } : {}),
      }, exec, timeoutMs + 15_000)
      return json({
        resource: mount.resource,
        exit: result.exit,
        stdout: result.stdout ?? '',
        stderr: result.stderr ?? '',
        seconds: result.seconds,
        truncated: result.truncated ?? { stdout: false, stderr: false },
      })
    },
  )
}

function terminalTool(runtime) {
  return tool(
    TOOL_NAMES.terminal,
    'Drive an interactive terminal on an SSH resource mounted with ssh:terminal. open starts a shell, write sends text (end lines with \\n), read waits for output, close ends it. The terminal lives on the trusted side; the instance never speaks SSH.',
    {
      resource: { type: 'string', description: 'Mounted resource name. Omit when exactly one resource is mounted.' },
      action: { type: 'string', enum: ['open', 'write', 'read', 'close'], required: true, description: 'Terminal operation.' },
      terminal: { type: 'string', description: 'Terminal id returned by action "open". Required except for open.' },
      text: { type: 'string', description: 'Text to send for action "write". Include \\n to submit.' },
      waitMs: { type: 'integer', description: `For "read": how long to wait for output (0-${TERMINAL_WAIT_MAX_MS}).` },
    },
    async (raw, exec) => {
      const args = readObject(raw)
      const sessionId = requireSession(exec)
      const mount = await requireMount(runtime, {
        sessionId, args, capability: CAP_TERMINAL,
      })
      const action = readString(args.action, 'action', 16)
      if (!['open', 'write', 'read', 'close'].includes(action)) {
        throw new ExtensionError('bad_argument', 'action 只能是 open|write|read|close',
          '例如 action: "open" 先开一个终端。')
      }
      const body = { op: action }
      if (action === 'open') {
        const opened = await callMount(runtime, mount, MOUNT_ROUTES.terminal(mount.mount), body, exec, 60_000)
        return json({ resource: mount.resource, terminal: opened.id, alive: opened.alive === true,
          hint: '用 action:"write" + text 发命令，action:"read" 取输出，用完 action:"close"。' })
      }
      body.id = readString(args.terminal, 'terminal', 64)
      if (action === 'write') {
        body.data = readString(args.text, 'text', 32_768, { allowEmpty: true })
      }
      if (action === 'read') {
        body.wait_ms = readInteger(args.waitMs, 'waitMs', {
          min: 0, max: TERMINAL_WAIT_MAX_MS, fallback: 1000,
        })
      }
      const result = await callMount(runtime, mount, MOUNT_ROUTES.terminal(mount.mount), body, exec, 45_000)
      return json({
        resource: mount.resource,
        terminal: result.id,
        ...(action === 'close'
          ? { alive: false }
          : {
              alive: result.alive === true,
              ...(action === 'read'
                ? { output: result.output ?? '', dropped: result.dropped === true,
                    ...(result.alive === true ? {} : { exit: result.exit ?? null }) }
                : {}),
            }),
      })
    },
  )
}

function uploadTool(runtime) {
  return tool(
    TOOL_NAMES.upload,
    'Upload one local file (inside this DSH instance) to a resource mounted with ssh:transfer. The bytes travel through the trusted broker; the instance never opens an SSH connection.',
    {
      resource: { type: 'string', description: 'Mounted resource name. Omit when exactly one resource is mounted.' },
      localPath: { type: 'string', required: true, description: 'Local file path (absolute, or relative to the session working directory).' },
      remotePath: { type: 'string', required: true, description: 'Destination path on the remote host.' },
      overwrite: { type: 'boolean', description: 'Replace an existing remote file (default false).' },
    },
    async (raw, exec) => {
      const args = readObject(raw)
      const sessionId = requireSession(exec)
      const mount = await requireMount(runtime, {
        sessionId, args, capability: CAP_TRANSFER,
      })
      const localPath = resolveLocal(sessionCwd(exec), readString(args.localPath, 'localPath', 4096))
      const remotePath = readString(args.remotePath, 'remotePath', 4096)
      let data
      try {
        data = await fsp.readFile(localPath)
      } catch (error) {
        throw new ExtensionError('local_read_failed', `本地读不到 ${localPath}`,
          error?.code === 'ENOENT' ? '检查路径是否存在，或用绝对路径。' : '检查该文件的读权限。')
      }
      if (data.length > FILE_MAX_BYTES) {
        throw new ExtensionError('file_too_large',
          `文件超过 ${FILE_MAX_BYTES / (1024 * 1024)} MiB 的单次上限`,
          '在实例里先用 tar/zip 分片，或让用户在目标机上直接放置。')
      }
      const result = await callMount(runtime, mount, MOUNT_ROUTES.upload(mount.mount), {
        path: remotePath,
        content_b64: data.toString('base64'),
        overwrite: args.overwrite === true,
      }, exec, 120_000)
      return json({ resource: mount.resource, localPath, remotePath, bytes: result.bytes ?? data.length })
    },
  )
}

function downloadTool(runtime) {
  return tool(
    TOOL_NAMES.download,
    'Download one remote file into this DSH instance from a resource mounted with ssh:transfer. Returns the local path and byte count.',
    {
      resource: { type: 'string', description: 'Mounted resource name. Omit when exactly one resource is mounted.' },
      remotePath: { type: 'string', required: true, description: 'File path on the remote host.' },
      localPath: { type: 'string', required: true, description: 'Where to write it locally (absolute, or relative to the session working directory).' },
      overwrite: { type: 'boolean', description: 'Replace an existing local file (default false).' },
    },
    async (raw, exec) => {
      const args = readObject(raw)
      const sessionId = requireSession(exec)
      const mount = await requireMount(runtime, {
        sessionId, args, capability: CAP_TRANSFER,
      })
      const remotePath = readString(args.remotePath, 'remotePath', 4096)
      const localPath = resolveLocal(sessionCwd(exec), readString(args.localPath, 'localPath', 4096))
      if (args.overwrite !== true) {
        const exists = await fsp.stat(localPath).then(() => true, () => false)
        if (exists) {
          throw new ExtensionError('file_exists', `本地文件已存在：${localPath}`,
            '把 overwrite 设为 true，或换一个 localPath。')
        }
      }
      const result = await callMount(runtime, mount, MOUNT_ROUTES.download(mount.mount), {
        path: remotePath,
        max_bytes: FILE_MAX_BYTES,
      }, exec, 120_000)
      const data = Buffer.from(String(result.content_b64 ?? ''), 'base64')
      try {
        await fsp.mkdir(path.dirname(localPath), { recursive: true })
        await fsp.writeFile(localPath, data)
      } catch (error) {
        throw new ExtensionError('local_write_failed', `本地写不了 ${localPath}`,
          error?.code === 'EACCES' ? '换一个可写目录。' : '检查目录是否存在、是否有写权限。')
      }
      return json({ resource: mount.resource, remotePath, localPath, bytes: data.length })
    },
  )
}

// ---------------------------------------------------------------- approval
/**
 * Ask a human before every gated call on an approval mount.
 *
 * A resolution failure returns `next()` so the tool body can report the precise
 * reason (no mount, wrong capability, ambiguity); no action is taken either way.
 */
function createApprovalGate(runtime) {
  return async function approvalGate(exec, next) {
    if (isFullAccess()) return next()
    if (!GATED.has(exec?.name)) return next()
    const sessionId = exec?.agent?.session?.id
    if (!sessionId) return next()
    let mount
    try {
      mount = await requireMount(runtime, {
        sessionId: String(sessionId),
        args: readObject(exec.arguments),
        capability: CAPABILITY_BY_TOOL[exec.name],
      })
    } catch {
      return next()
    }
    if (mount.approval !== true) return next()
    // A terminal asks once to open and once per submitted command; reading
    // output and closing do not need a fresh human decision.
    if (exec.name === TOOL_NAMES.terminal) {
      const action = String(readObject(exec.arguments).action ?? '')
      if (action !== 'open' && action !== 'write') return next()
    }
    return {
      kind: 'ask',
      reason: `dsh-mu ssh: ${exec.name} on resource ${mount.resource}`,
      displayReason: {
        en: `Allow ${exec.name} on SSH resource "${mount.label ?? mount.resource}"?`,
        zh: `允许在 SSH 资源「${mount.label ?? mount.resource}」上执行这一步？`,
      },
    }
  }
}

export function registerTools(ctx, runtime) {
  const definitions = [
    listTool(runtime), execTool(runtime), terminalTool(runtime), uploadTool(runtime), downloadTool(runtime),
  ]
  const disposers = definitions.map(definition => ctx.tools.register(definition))
  const offApproval = ctx.on('tools/pre-execute', createApprovalGate(runtime))
  return () => {
    if (typeof offApproval === 'function') offApproval()
    for (const dispose of disposers.reverse()) {
      if (typeof dispose === 'function') dispose()
    }
  }
}

export const TOOLS = { GATED, CAPABILITY_BY_TOOL }
