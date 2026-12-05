/**
 * The instance-side client for service P.
 *
 * The plugin never scans ports, never dials a resource and never stores a
 * credential.  In production it talks to the extension's **api unix socket**
 * (`/run/dsh-mu/<extension>/api.sock`, with the legacy `/run/dsh-mu-ext/...` fallback), which the platform binds read-only
 * into every instance; there is no TCP address to discover.  For development a
 * TCP fake broker may be selected explicitly (`brokerUrl` / `DSHMU_BROKER_URL`).
 * The instance token is read once from `${DSH_HOME}/.dsh-mu/broker.fifo` (or a
 * one-shot `broker.token`), kept only in memory, and re-obtained by pairing when
 * P does not know it.
 *
 * @module @dsh-mu/dsh-ssh/broker
 */
import fs from 'node:fs'
import fsp from 'node:fs/promises'
import http from 'node:http'
import path from 'node:path'
import {
  API_SOCKET, DECLARED_API_SOCKET, ERROR_CODES, HOST_API_SOCKET, PLUGIN_VERSION, ROUTES,
} from './protocol.js'
import {
  ExtensionError, PairingPending, asExtensionError, socketUnreachableError,
  unreachableError,
} from './errors.js'

const TOKEN_MAX = 4096
const LOOPBACK_HOSTS = new Set(['127.0.0.1', '::1', 'localhost'])

const sleep = ms => new Promise(resolve => { setTimeout(resolve, ms) })

/** Read and remove a one-shot token file; missing is not an error. */
export async function readOneShotFile(file, { logger } = {}) {
  try {
    const text = await fsp.readFile(file, 'utf8')
    await fsp.rm(file, { force: true })
    const token = text.trim().slice(0, TOKEN_MAX)
    if (token) logger?.debug?.(`dsh-mu-ssh: took a one-shot token from ${file}`)
    return token
  } catch (error) {
    if (error?.code !== 'ENOENT') logger?.debug?.(`dsh-mu-ssh: cannot read ${file}: ${error?.code ?? error}`)
    return ''
  }
}

/**
 * Read a token from a FIFO without blocking the event loop.
 *
 * The writer (the platform) writes the token once and closes, so the read
 * ends with EOF.  `O_NONBLOCK` keeps a not-yet-written FIFO from hanging
 * plugin startup; retries give a writer that starts a moment later a chance.
 */
export async function readFifoToken(file, { timeoutMs = 1200, attempts = 3, gapMs = 800, logger } = {}) {
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    let handle
    try {
      handle = await fsp.open(file, fs.constants.O_RDONLY | fs.constants.O_NONBLOCK)
    } catch (error) {
      if (error?.code === 'ENOENT') return ''
      logger?.debug?.(`dsh-mu-ssh: cannot open ${file}: ${error?.code ?? error}`)
      return ''
    }
    let text = ''
    const buffer = Buffer.alloc(1024)
    const deadline = Date.now() + timeoutMs
    try {
      while (Date.now() < deadline && text.length < TOKEN_MAX) {
        let result
        try {
          result = await handle.read(buffer, 0, buffer.length, null)
        } catch (error) {
          if (error?.code === 'EAGAIN') { await sleep(40); continue }
          break
        }
        if (!result || result.bytesRead === 0) {
          // End of a writer's data means done; with no writer yet, stay open
          // (a writer's open() unblocks only while a reader holds the FIFO).
          if (text.length > 0) break
          await sleep(40)
          continue
        }
        text += buffer.subarray(0, result.bytesRead).toString('utf8')
      }
    } finally {
      await handle.close().catch(() => {})
    }
    const token = text.trim().slice(0, TOKEN_MAX)
    if (token) {
      await fsp.rm(file, { force: true }).catch(() => {})
      logger?.debug?.('dsh-mu-ssh: took the bootstrap token from broker.fifo')
      return token
    }
    if (attempt + 1 < attempts) await sleep(gapMs)
  }
  return ''
}

/** Enforce the one address the plugin may ever dial: a loopback broker. */
export function validateBrokerUrl(raw) {
  let url
  try {
    url = new URL(String(raw))
  } catch {
    throw new ExtensionError(ERROR_CODES.brokerUnreachable, 'broker 地址不是合法 URL',
      '检查 DSH_HOME/.dsh-mu/broker.url（插件只接受 http://127.0.0.1:端口）')
  }
  const host = url.hostname.replace(/^\[|\]$/g, '')
  if (url.protocol !== 'http:' || !LOOPBACK_HOSTS.has(host)) {
    throw new ExtensionError(ERROR_CODES.brokerUnreachable, 'broker 地址不是 loopback',
      '插件只允许连 127.0.0.1；地址与凭据不出宿主（docs/18 §4.2）')
  }
  return `${url.protocol}//${url.host}`
}

export function resolveBrokerUrl({ brokerUrl = '', env = process.env, home } = {}) {
  const candidates = []
  if (brokerUrl) candidates.push(brokerUrl)
  if (env.DSHMU_BROKER_URL) candidates.push(env.DSHMU_BROKER_URL)
  if (home) {
    try {
      const text = fs.readFileSync(path.join(home, '.dsh-mu', 'broker.url'), 'utf8')
      if (text.trim()) candidates.push(text.trim())
    } catch {
      /* not written yet: fall through to the manifest port */
    }
  }
  // No explicit TCP override: use the api unix socket (production).
  return candidates.length > 0 ? validateBrokerUrl(candidates[0]) : ''
}

export class Broker {
  #token = ''
  #identity = null
  #pairing = null
  #provisioning = null
  #base = ''

  constructor({ instance = 'local', label = '', home, env = process.env, brokerUrl = '',
    socketPath = '', fetchImpl, logger, requestTimeoutMs = 30_000 } = {}) {
    this.instance = instance
    this.label = label
    this.home = home
    this.env = env
    this.configuredUrl = brokerUrl
    const candidates = [
      socketPath,
      env.DSHMU_EXT_API_SOCK,
      API_SOCKET,
      HOST_API_SOCKET,
      DECLARED_API_SOCKET,
    ].map(value => String(value ?? '').trim()).filter(Boolean)
    this.socketPath = candidates.find(candidate => fs.existsSync(candidate)) || API_SOCKET
    this.fetchImpl = fetchImpl ?? ((...args) => fetch(...args))
    this.logger = logger
    this.requestTimeoutMs = requestTimeoutMs
  }

  /** TCP dev broker base URL, or '' when the api unix socket is used. */
  baseUrl() {
    if (!this.#base) {
      this.#base = resolveBrokerUrl({ brokerUrl: this.configuredUrl, env: this.env, home: this.home })
    }
    return this.#base
  }

  /** Panel/debug view of the connection; never includes the token or the URL. */
  async status() {
    try {
      const identity = await this.ensureSession()
      this.#pairing = null
      return {
        connected: true,
        instance: identity.instance,
        user: identity.user,
        kind: identity.kind,
      }
    } catch (error) {
      if (error instanceof PairingPending) {
        // A pending pairing is polled here, so the panel's 3 s refresh notices
        // the approval without a separate endpoint.
        let poll = null
        try {
          poll = await this.pollPairing()
        } catch (pollError) {
          const fault = asExtensionError(pollError)
          return { connected: false, code: fault.code, message: fault.message, hint: fault.hint }
        }
        if (poll?.approved) {
          const identity = await this.ensureSession()
          this.#pairing = null
          return { connected: true, instance: identity.instance, user: identity.user, kind: identity.kind }
        }
        if (poll && poll.state !== 'pending') {
          return {
            connected: false,
            code: `pairing_${poll.state}`,
            message: poll.message || '配对已失效',
            hint: '点「重新检测」重新申请配对码。',
            pairing: null,
          }
        }
        return {
          connected: false,
          code: error.code,
          message: error.message,
          hint: error.hint,
          pairing: {
            ...error.extra,
            ...(poll?.user_code ? { user_code: poll.user_code, expires_in: poll.expires_in } : {}),
          },
        }
      }
      const fault = asExtensionError(error)
      return { connected: false, code: fault.code, message: fault.message, hint: fault.hint }
    }
  }

  async ensureSession({ force = false } = {}) {
    if (!force && this.#token) {
      if (!this.#identity) this.#identity = await this.#request('GET', ROUTES.whoami, { token: this.#token })
      return this.#identity
    }
    if (this.#provisioning) return this.#provisioning
    this.#provisioning = this.#provision().finally(() => { this.#provisioning = null })
    return this.#provisioning
  }

  async #provision() {
    this.#token = ''
    this.#identity = null
    let token = ''
    try {
      token = await this.#readToken()
    } catch (error) {
      this.logger?.debug?.(`dsh-mu-ssh: token discovery failed: ${error?.code ?? error}`)
    }
    if (!token) {
      const pair = await this.requestPairing()
      if (pair === null) {
        // A trusted instance is auto-approved: P already returned a token.
        this.#identity = await this.#request('GET', ROUTES.whoami, { token: this.#token })
        return this.#identity
      }
      throw new PairingPending(pair)
    }
    this.#token = token
    try {
      this.#identity = await this.#request('GET', ROUTES.whoami, { token })
    } catch (error) {
      if (error?.code === ERROR_CODES.unauthorized) {
        this.#token = ''
        const pair = await this.requestPairing()
        if (pair === null) {
          this.#identity = await this.#request('GET', ROUTES.whoami, { token: this.#token })
          return this.#identity
        }
        throw new PairingPending(pair)
      }
      throw error
    }
    return this.#identity
  }

  async #readToken() {
    const envToken = String(this.env.DSHMU_BROKER_TOKEN ?? '').trim()
    if (envToken) return envToken.slice(0, TOKEN_MAX)
    const dir = path.join(this.home, '.dsh-mu')
    const fifo = await readFifoToken(path.join(dir, 'broker.fifo'), { logger: this.logger })
    if (fifo) return fifo
    return readOneShotFile(path.join(dir, 'broker.token'), { logger: this.logger })
  }

  /** Start (or reuse) the human-approved pairing flow; resolves `null` when auto-approved. */
  requestPairing() {
    if (!this.#pairing) this.#pairing = this.#startPairing()
    return this.#pairing
  }

  async #startPairing() {
    const doc = await this.#request('POST', ROUTES.pair, {
      body: { instance: this.instance, label: this.label },
    })
    if (doc.state === 'approved' && doc.token) {
      this.#token = doc.token
      this.#identity = null
      this.#pairing = null
      return null
    }
    return {
      pair: doc.pair,
      user_code: doc.user_code,
      expires_in: doc.expires_in,
      poll_after_ms: doc.poll_after_ms ?? 2000,
      started: Date.now(),
    }
  }

  /** Poll the pending pairing; returns `{approved}`, `{state, ...}` or throws. */
  async pollPairing() {
    const pairing = this.#pairing ? await this.#pairing : await this.requestPairing()
    if (!pairing) return { approved: true, state: 'approved' }
    if (pairing.expires_in > 0 && Date.now() > pairing.started + pairing.expires_in * 1000) {
      this.#pairing = null
      return { approved: false, state: 'expired' }
    }
    const doc = await this.#request('POST', `${ROUTES.pair}/${encodeURIComponent(pairing.pair)}`)
    if (doc.state === 'approved') {
      this.#token = doc.token
      this.#identity = null
      this.#pairing = null
      return { approved: true, state: 'approved' }
    }
    if (doc.state === 'denied' || doc.state === 'expired') {
      this.#pairing = null
      return { approved: false, state: doc.state, message: doc.message ?? '' }
    }
    return {
      approved: false,
      state: 'pending',
      pair: pairing.pair,
      user_code: pairing.user_code,
      expires_in: doc.expires_in ?? pairing.expires_in,
    }
  }

  /** Throw away the cached token and start over (panel "重新检测"). */
  reset() {
    this.#token = ''
    this.#identity = null
    this.#pairing = null
    this.#base = ''
  }

  async resources() {
    const doc = await this.call('GET', ROUTES.resources)
    return Array.isArray(doc.resources) ? doc.resources : []
  }

  async mounts(sessionId, ancestors = []) {
    const query = new URLSearchParams({ session: sessionId })
    if (ancestors.length > 0) query.set('ancestors', ancestors.join(','))
    const doc = await this.call('GET', `${ROUTES.mounts}?${query.toString()}`)
    return Array.isArray(doc.mounts) ? doc.mounts : []
  }

  async mount({ sessionId, resource, caps, approval = false }) {
    return this.call('POST', ROUTES.mounts, {
      session: sessionId,
      resource,
      ...(Array.isArray(caps) ? { caps } : {}),
      approval: Boolean(approval),
    }, { timeoutMs: 30_000 })
  }

  async unmount(mountId) {
    return this.call('DELETE', `${ROUTES.mounts}/${encodeURIComponent(mountId)}`)
  }

  /** Toggle per-command approval on a live mount, without remounting. */
  async setApproval(mountId, approval) {
    return this.call('POST', `${ROUTES.mounts}/${encodeURIComponent(mountId)}/approval`, {
      approval: Boolean(approval),
    })
  }

  /** One business call with a transparent single re-auth on 401. */
  async call(method, route, body, { timeoutMs, retryAuth = true, signal } = {}) {
    await this.ensureSession()
    try {
      return await this.#request(method, route, { body, token: this.#token, timeoutMs, signal })
    } catch (error) {
      if (retryAuth && error?.code === ERROR_CODES.unauthorized) {
        this.#token = ''
        this.#identity = null
        this.#base = ''
        await this.ensureSession({ force: true })
        return this.#request(method, route, { body, token: this.#token, timeoutMs, signal })
      }
      throw error
    }
  }

  async #request(method, route, { body, token, timeoutMs, signal } = {}) {
    const headers = {
      'X-DSHMU-Plugin': `dsh-mu-ssh/${PLUGIN_VERSION}`,
      'X-DSHMU-Instance': this.instance,
      Accept: 'application/json',
    }
    if (body !== undefined) headers['Content-Type'] = 'application/json'
    if (token) headers.Authorization = `Bearer ${token}`
    const payload = body === undefined ? undefined : JSON.stringify(body)
    const base = this.baseUrl()
    if (base) return this.#tcpRequest(base, method, route, headers, payload, timeoutMs, signal)
    return this.#socketRequest(method, route, headers, payload, timeoutMs, signal)
  }

  /** HTTP over the api unix socket (production transport; no ports). */
  #socketRequest(method, route, headers, payload, timeoutMs, signal) {
    const budget = Math.max(1000, Number(timeoutMs) || this.requestTimeoutMs)
    return new Promise((resolve, reject) => {
      let settled = false
      let timer
      const finish = (error, value) => {
        if (settled) return
        settled = true
        if (timer) clearTimeout(timer)
        if (error) reject(error)
        else resolve(value)
      }
      const request = http.request({
        socketPath: this.socketPath,
        path: route,
        method,
        headers: { ...headers, ...(payload === undefined ? {} : { 'Content-Length': Buffer.byteLength(payload) }) },
      }, response => {
        const chunks = []
        response.on('data', chunk => chunks.push(chunk))
        response.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8')
          let doc = {}
          if (text) {
            try {
              doc = JSON.parse(text)
            } catch {
              doc = { raw: text.slice(0, 400) }
            }
          }
          const status = response.statusCode ?? 0
          if (status < 200 || status >= 300) {
            const fault = doc?.error ?? {}
            const code = typeof fault.code === 'string' && fault.code ? fault.code : `http_${status}`
            finish(new ExtensionError(code, fault.message ?? `扩展服务返回 ${status}`,
              fault.hint ?? '', { status }))
            return
          }
          finish(null, doc)
        })
        response.on('error', error => finish(error))
      })
      timer = setTimeout(() => {
        request.destroy(new Error('timeout'))
      }, budget)
      timer.unref?.()
      const onAbort = () => request.destroy(new Error('aborted'))
      if (signal) {
        if (signal.aborted) onAbort()
        else signal.addEventListener('abort', onAbort, { once: true })
      }
      request.on('error', error => {
        if (signal) signal.removeEventListener?.('abort', onAbort)
        if (error?.code === 'ENOENT' || error?.code === 'ECONNREFUSED' || error?.code === 'EACCES') {
          finish(socketUnreachableError(`${this.socketPath}: ${error.code}`))
        } else if (error?.message === 'timeout') {
          finish(new ExtensionError(ERROR_CODES.timeout, '扩展服务响应超时',
            '稍后重试；若持续超时，运行 dsh-muctl ext logs ssh'))
        } else if (error?.message === 'aborted') {
          finish(new ExtensionError('aborted', '请求已取消', ''))
        } else {
          finish(socketUnreachableError(error?.code ?? error?.message ?? ''))
        }
      })
      if (payload !== undefined) request.write(payload)
      request.end()
    })
  }

  async #tcpRequest(base, method, route, headers, payload, timeoutMs, signal) {
    const timeout = AbortSignal.timeout(Math.max(1000, Number(timeoutMs) || this.requestTimeoutMs))
    const init = {
      method,
      headers,
      signal: signal ? AbortSignal.any([timeout, signal]) : timeout,
    }
    if (payload !== undefined) init.body = payload
    let response
    try {
      response = await this.fetchImpl(`${base}${route}`, init)
    } catch (error) {
      if (error?.name === 'TimeoutError') {
        throw new ExtensionError(ERROR_CODES.timeout, '扩展服务响应超时',
          '稍后重试；若持续超时，运行 dsh-muctl ext logs ssh')
      }
      this.#base = ''
      throw unreachableError(error?.cause?.code ?? error?.code ?? '')
    }
    const text = await response.text().catch(() => '')
    let doc = {}
    if (text) {
      try {
        doc = JSON.parse(text)
      } catch {
        doc = { raw: text.slice(0, 400) }
      }
    }
    if (!response.ok) {
      const fault = doc?.error ?? {}
      const code = typeof fault.code === 'string' && fault.code ? fault.code : `http_${response.status}`
      throw new ExtensionError(code, fault.message ?? `扩展服务返回 ${response.status}`,
        fault.hint ?? '', { status: response.status })
    }
    return doc
  }
}
