#!/usr/bin/env node
/**
 * A fake service P for developing the plugin without the platform.
 *
 * It speaks the same wire contract as `p/broker.py` (docs/protocol.md) and
 * keeps everything in memory.  Two uses:
 *
 *   node scripts/broker-fake.mjs --port 8790            # manual development
 *   const fake = await createFakeBroker()               # unit tests
 *
 * What it fakes: pairing (auto-approved unless `pair: 'pending'`), the resource
 * catalog, session-scoped mounts, exec, terminal, tunnel and file transfer.
 * Resources carry a real-looking address on purpose — the plugin tests assert
 * that no output ever contains it.
 */
import http from 'node:http'
import { mkdirSync, unlinkSync } from 'node:fs'
import path from 'node:path'

const DEFAULT_RESOURCES = [
  { id: 'docker-a', label: 'dockerA', caps: ['ssh:exec', 'ssh:terminal', 'ssh:transfer'], address: '10.1.2.3:22' },
  { id: 'db-prod', label: 'db-prod', caps: ['ssh:exec'], address: '10.9.8.7:22' },
]

function send(response, status, payload) {
  const body = Buffer.from(JSON.stringify(payload))
  response.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': String(body.length),
  })
  response.end(body)
}

function failure(response, status, code, message, hint = '') {
  send(response, status, { error: { code, message, hint } })
}

async function readBody(request) {
  const chunks = []
  for await (const chunk of request) chunks.push(chunk)
  if (chunks.length === 0) return {}
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8'))
  } catch {
    return {}
  }
}

export async function createFakeBroker({ token = 'fake-token', resources = DEFAULT_RESOURCES,
  pair = 'approved', port = 0, socketPath = '' } = {}) {
  const mounts = new Map()
  const terminals = new Map()
  const files = new Map()
  const requests = []
  let counter = 0
  let pairState = pair

  const server = http.createServer(async (request, response) => {
    const url = new URL(request.url ?? '/', 'http://127.0.0.1')
    const path = url.pathname.replace(/\/+$/, '') || '/'
    const method = request.method ?? 'GET'
    const body = method === 'POST' ? await readBody(request) : {}
    requests.push({ method, path, body: JSON.parse(JSON.stringify(body)) })

    if (method === 'GET' && path === '/health') {
      return send(response, 200, { ok: true, service: 'fake-broker', version: '1.0.0' })
    }
    if (method === 'POST' && path === '/broker/v1/pair') {
      if (pairState === 'pending') {
        return send(response, 200, {
          state: 'pending', pair: 'p-fake', user_code: 'ABC234', expires_in: 600, poll_after_ms: 2000,
        })
      }
      if (pairState === 'denied') return send(response, 200, { state: 'denied', message: '管理员拒绝了本次配对' })
      return send(response, 200, { state: 'approved', token, expires_in: 43200, user: 'alice', instance: body.instance })
    }
    if (method === 'POST' && path.startsWith('/broker/v1/pair/')) {
      if (pairState === 'pending') return send(response, 200, { state: 'pending', expires_in: 590 })
      if (pairState === 'denied') return send(response, 200, { state: 'denied', message: '管理员拒绝了本次配对' })
      return send(response, 200, { state: 'approved', token, expires_in: 43200 })
    }

    const header = request.headers.authorization ?? ''
    const presented = header.toLowerCase().startsWith('bearer ') ? header.slice(7).trim() : ''
    if (presented !== token && !presented.startsWith('mount-token-')) {
      return failure(response, 401, 'unauthorized', '缺少或无效的令牌', '插件会自动重新配对')
    }
    const identity = { instance: request.headers['x-dshmu-instance'] ?? 'test', user: 'alice' }

    if (method === 'GET' && path === '/broker/v1/whoami') {
      return send(response, 200, { ...identity, kind: 'session', plugin: 'test' })
    }
    if (method === 'GET' && path === '/broker/v1/resources') {
      return send(response, 200, {
        resources: resources.map(row => ({ id: row.id, kind: 'ssh', caps: row.caps, label: row.label })),
      })
    }
    if (method === 'GET' && path === '/broker/v1/mounts') {
      const session = url.searchParams.get('session') ?? ''
      const ancestors = (url.searchParams.get('ancestors') ?? '').split(',').filter(Boolean)
      const family = new Set([session, ...ancestors])
      const rows = [...mounts.values()]
        .filter(row => family.has(row.session))
        .map(row => ({
          mount: row.mount,
          resource: row.resource,
          label: row.label,
          caps: row.caps,
          approval: row.approval,
          expires_in: 43200,
          inherited_from: row.session === session ? null : row.session,
        }))
      return send(response, 200, { mounts: rows })
    }
    if (method === 'POST' && path === '/broker/v1/mounts') {
      const resource = resources.find(row => row.id === body.resource)
      if (!resource) return failure(response, 404, 'unknown_resource', `资源 ${body.resource} 不存在`, '请管理员添加')
      const allowed = resource.caps
      const wanted = Array.isArray(body.caps) && body.caps.length > 0
        ? body.caps.filter(cap => allowed.includes(cap))
        : allowed
      if (wanted.length === 0) return failure(response, 403, 'capability_denied', '申请的能力不在该资源允许范围内', '')
      counter += 1
      const mount = {
        mount: `m-fake${counter}`,
        token: `mount-token-${counter}`,
        resource: resource.id,
        label: resource.label,
        caps: wanted,
        approval: body.approval === true,
        session: String(body.session ?? ''),
        expires_in: 43200,
      }
      mounts.set(mount.mount, mount)
      return send(response, 200, { ...mount, expires_at: 0 })
    }

    const mountMatch = /^\/broker\/v1\/mounts\/([\w.-]+)(\/.*)?$/.exec(path)
    if (mountMatch) {
      const mount = mounts.get(mountMatch[1])
      if (!mount) return failure(response, 404, 'no_such_mount', '该挂载不存在或已过期', '请在面板重新挂载')
      const sub = mountMatch[2] ?? ''
      if (method === 'DELETE' && sub === '') {
        mounts.delete(mount.mount)
        return send(response, 200, { ok: true, mount: mount.mount })
      }
      if (mount.approval && body.approved !== true) {
        return failure(response, 403, 'approval_required', '这个挂载要求每一步都由人确认', '在面板确认后再试')
      }
      if (method === 'POST' && sub === '/ssh/exec') {
        if (!mount.caps.includes('ssh:exec')) return failure(response, 403, 'capability_denied', '该挂载没有 ssh:exec 权限', '')
        return send(response, 200, {
          stdout: `ran: ${body.command}\n`,
          stderr: '',
          exit: 0,
          seconds: 0.01,
          truncated: { stdout: false, stderr: false },
        })
      }
      if (method === 'POST' && sub === '/ssh/terminal') {
        if (!mount.caps.includes('ssh:terminal')) return failure(response, 403, 'capability_denied', '该挂载没有 ssh:terminal 权限', '')
        if (body.op === 'open') {
          const id = `t-fake${++counter}`
          terminals.set(id, { buffer: '' })
          return send(response, 200, { id, alive: true })
        }
        const terminal = terminals.get(String(body.id))
        if (!terminal) return failure(response, 404, 'unknown_terminal', '终端不存在或已关闭', '重新 open')
        if (body.op === 'write') {
          terminal.buffer += `line: ${String(body.data ?? '').trimEnd()}\n`
          return send(response, 200, { id: body.id, alive: true, accepted: true })
        }
        if (body.op === 'read') {
          const output = terminal.buffer
          terminal.buffer = ''
          return send(response, 200, { id: body.id, output, alive: true, dropped: false, exit: null })
        }
        if (body.op === 'close') {
          terminals.delete(String(body.id))
          return send(response, 200, { id: body.id, alive: false })
        }
        return failure(response, 400, 'bad_op', 'op 只能是 open|write|read|close', '')
      }
      if (method === 'POST' && sub === '/ssh/upload') {
        if (!mount.caps.includes('ssh:transfer')) return failure(response, 403, 'capability_denied', '该挂载没有 ssh:transfer 权限', '')
        const data = Buffer.from(String(body.content_b64 ?? ''), 'base64')
        files.set(String(body.path), data)
        return send(response, 200, { bytes: data.length })
      }
      if (method === 'POST' && sub === '/ssh/download') {
        if (!mount.caps.includes('ssh:transfer')) return failure(response, 403, 'capability_denied', '该挂载没有 ssh:transfer 权限', '')
        const data = files.get(String(body.path))
        if (!data) return failure(response, 404, 'download_failed', '远端没有这个文件', '检查路径')
        return send(response, 200, { bytes: data.length, content_b64: data.toString('base64') })
      }
      if (method === 'POST' && sub === '/tunnel') {
        return send(response, 200, { port: 1, expires_at: 0 })
      }
    }
    return failure(response, 404, 'no_route', `没有这个接口：${path}`, '参见 docs/protocol.md')
  })

  if (socketPath) {
    try { unlinkSync(socketPath) } catch { /* no stale socket */ }
    mkdirSync(path.dirname(socketPath), { recursive: true })
    await new Promise((resolve, reject) => {
      server.once('error', reject)
      server.listen(socketPath, resolve)
    })
    return {
      url: '',
      port: 0,
      socketPath,
      token,
      mounts,
      requests,
      resources,
      close: () => new Promise(resolve => server.close(resolve)),
      approvePair() { pairState = 'approved' },
      denyPair() { pairState = 'denied' },
    }
  }
  await new Promise(resolve => server.listen(port, '127.0.0.1', resolve))
  const bound = server.address().port
  return {
    url: `http://127.0.0.1:${bound}`,
    port: bound,
    token,
    mounts,
    requests,
    resources,
    close: () => new Promise(resolve => server.close(resolve)),
    approvePair() { pairState = 'approved' },
    denyPair() { pairState = 'denied' },
  }
}

const invokedDirectly = process.argv[1] && import.meta.url === new URL(`file://${process.argv[1]}`).href
if (invokedDirectly) {
  const args = process.argv.slice(2)
  const portArg = args.indexOf('--port')
  const port = portArg >= 0 ? Number(args[portArg + 1]) : 0
  const fake = await createFakeBroker({ port, pair: args.includes('--pending') ? 'pending' : 'approved' })
  console.log(`[broker-fake] ${fake.url} token=${fake.token} resources=${fake.resources.length}`)
  console.log('[broker-fake] point the plugin at it with DSHMU_BROKER_URL / DSHMU_BROKER_TOKEN')
  const stop = () => { void fake.close().then(() => process.exit(0)) }
  process.on('SIGINT', stop)
  process.on('SIGTERM', stop)
}
