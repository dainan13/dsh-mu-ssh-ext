/**
 * The panel's same-origin HTTP API.
 *
 * The browser never talks to service P: it calls these routes on the DSH web
 * server, and this module (running in the instance) talks to P over loopback.
 * Responses carry resource names, capabilities and status only — never an
 * address, a port, a token or a username.
 *
 * @module @dsh-mu/dsh-ssh/api
 */
import { CAPABILITIES, FILE_MAX_BYTES, EXEC_DEFAULT_TIMEOUT_MS, isCapability } from './protocol.js'
import { ExtensionError, asExtensionError } from './errors.js'
import { listMounts } from './sessions.js'
import { isFullAccess, permissionMode } from './permissions.js'

const MAX_PANEL_BODY = 64 * 1024

function sendJson(response, status, payload) {
  const body = Buffer.from(JSON.stringify(payload))
  response.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': String(body.length),
    'Cache-Control': 'no-store',
  })
  response.end(body)
}

async function readJson(request) {
  const chunks = []
  let size = 0
  for await (const chunk of request) {
    size += chunk.length
    if (size > MAX_PANEL_BODY) {
      throw new ExtensionError('body_too_large', '请求体过大', '只提交必要字段。')
    }
    chunks.push(chunk)
  }
  if (chunks.length === 0) return {}
  try {
    const doc = JSON.parse(Buffer.concat(chunks).toString('utf8'))
    return doc && typeof doc === 'object' && !Array.isArray(doc) ? doc : {}
  } catch {
    throw new ExtensionError('bad_json', '请求体不是合法 JSON', '刷新页面后重试。')
  }
}

function requireSession(value) {
  const sessionId = String(value ?? '').trim()
  if (!sessionId) {
    throw new ExtensionError('missing_session', '缺少当前会话', '刷新页面后重试；或先打开一个会话。')
  }
  return sessionId
}

async function stateView(runtime, config, sessionParam) {
  const sessionId = sessionParam ? String(sessionParam) : ''
  const view = { broker: await runtime.broker.status(), mounts: [], resources: [] }
  if (view.broker.connected) {
    try {
      const resources = await runtime.broker.resources()
      view.resources = resources.map(row => ({
        resource: row.id,
        label: row.label ?? row.id,
        caps: Array.isArray(row.caps) ? row.caps.filter(isCapability) : [],
      }))
      if (sessionId) {
        view.mounts = (await listMounts(runtime, sessionId)).map(row => ({
          mount: row.mount,
          resource: row.resource,
          label: row.label ?? row.resource,
          caps: Array.isArray(row.caps) ? row.caps.filter(isCapability) : [],
          approval: row.approval === true,
          own: row.own === true,
          ...(row.inherited === true && row.inherited_from ? { inherited_from: row.inherited_from } : {}),
          expires_in: row.expires_in ?? null,
        }))
      }
    } catch (error) {
      const fault = asExtensionError(error)
      view.broker = { connected: false, code: fault.code, message: fault.message, hint: fault.hint }
      view.mounts = []
      view.resources = []
    }
  }
  return {
    instance: config.instance,
    session: sessionId || null,
    broker: view.broker,
    mounts: view.mounts,
    resources: view.resources,
    capabilities: CAPABILITIES,
    permissionMode: permissionMode(),
    approvalAvailable: !isFullAccess(),
    limits: { fileMaxBytes: FILE_MAX_BYTES, execDefaultTimeoutMs: EXEC_DEFAULT_TIMEOUT_MS },
  }
}

async function pairView(runtime) {
  // Explicit "re-check": forget the cached token and provision again.
  runtime.broker.reset()
  return stateView(runtime, runtime.config, '')
}

async function mountView(runtime, body) {
  const sessionId = requireSession(body.session)
  const resource = String(body.resource ?? '').trim()
  if (!resource) throw new ExtensionError('missing_resource', '缺少资源名', '刷新面板后重试。')
  const caps = Array.isArray(body.caps) ? body.caps.filter(isCapability) : undefined
  const doc = await runtime.broker.mount({
    sessionId,
    resource,
    ...(caps && caps.length > 0 ? { caps } : {}),
    approval: body.approval === true,
  })
  return {
    mount: doc.mount,
    resource: doc.resource,
    label: doc.label ?? doc.resource,
    caps: Array.isArray(doc.caps) ? doc.caps.filter(isCapability) : [],
    approval: doc.approval === true,
    expires_in: doc.expires_in ?? null,
  }
}

async function approvalView(runtime, mountId, sessionParam, body) {
  const sessionId = requireSession(sessionParam)
  const rows = await listMounts(runtime, sessionId)
  const target = rows.find(row => row.mount === mountId)
  if (!target) {
    throw new ExtensionError('mount_not_found', '本会话没有这个挂载', '刷新面板后重试。')
  }
  if (!target.own) {
    throw new ExtensionError('inherited_mount', '这个资源是从父会话继承的，不能在这里修改',
      '让父会话修改，或先结束父会话。')
  }
  const doc = await runtime.broker.setApproval(mountId, body.approval === true)
  return { ok: true, mount: mountId, approval: doc.approval === true }
}

async function unmountView(runtime, mountId, sessionParam) {
  const sessionId = requireSession(sessionParam)
  const rows = await listMounts(runtime, sessionId)
  const target = rows.find(row => row.mount === mountId)
  if (!target) {
    throw new ExtensionError('mount_not_found', '本会话没有这个挂载', '刷新面板后重试。')
  }
  if (!target.own) {
    throw new ExtensionError('inherited_mount', '这个资源是从父会话继承的，不能在这里卸载',
      '让父会话卸载，或先结束父会话。')
  }
  await runtime.broker.unmount(mountId)
  return { ok: true, mount: mountId, resource: target.resource }
}

const ROUTE_MOUNT = /^\/mounts\/([\w.-]{4,64})$/
const ROUTE_APPROVAL = /^\/mounts\/([\w.-]{4,64})\/approval$/

/** Register the panel routes on the DSH web server; returns the disposer. */
export function registerPanelApi(webServer, runtime, config) {
  return webServer.register({
    kind: 'prefix',
    path: config.apiPrefix,
    handler: (request, response) => {
      void (async () => {
        try {
          const url = new URL(request.url ?? '/', 'http://127.0.0.1')
          const tail = url.pathname.slice(config.apiPrefix.length).replace(/\/+$/, '') || '/'
          const method = request.method ?? 'GET'
          if (method === 'GET' && (tail === '/' || tail === '/state')) {
            sendJson(response, 200, await stateView(runtime, config, url.searchParams.get('session')))
            return
          }
          if (method === 'POST' && tail === '/pair') {
            sendJson(response, 200, await pairView(runtime))
            return
          }
          if (method === 'POST' && tail === '/mounts') {
            sendJson(response, 200, await mountView(runtime, await readJson(request)))
            return
          }
          const approvalMatch = ROUTE_APPROVAL.exec(tail)
          if (method === 'POST' && approvalMatch) {
            sendJson(response, 200, await approvalView(runtime, approvalMatch[1],
              url.searchParams.get('session'), await readJson(request)))
            return
          }
          const matched = ROUTE_MOUNT.exec(tail)
          if (method === 'DELETE' && matched) {
            sendJson(response, 200, await unmountView(runtime, matched[1],
              url.searchParams.get('session')))
            return
          }
          if (method === 'GET' && tail === '/health') {
            sendJson(response, 200, { ok: true, broker: await runtime.broker.status() })
            return
          }
          throw new ExtensionError('not_found', `没有这个接口：${tail}`,
            '面板只会调用 /state、/mounts、/pair。')
        } catch (error) {
          const fault = asExtensionError(error)
          sendJson(response, fault.code === 'mount_not_found' ? 404 : 400, fault.toPayload())
        }
      })()
    },
  })
}
