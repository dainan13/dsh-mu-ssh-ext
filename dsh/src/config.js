/**
 * Plugin configuration defaults.
 *
 * There is deliberately no credential and no address in this config: the only
 * knobs are the panel API prefix and optional broker overrides for development.
 * `${DSH_HOME}/.dsh-mu/broker.url` and `broker.fifo` remain the platform-owned
 * discovery mechanism (docs/18 §4.2).
 *
 * @module @dsh-mu/dsh-ssh/config
 */
import os from 'node:os'
import path from 'node:path'
import { API_PREFIX, API_SOCKET } from './protocol.js'

function normalizePrefix(value) {
  const text = String(value ?? '').trim() || API_PREFIX
  const withSlash = text.startsWith('/') ? text : `/${text}`
  return withSlash.replace(/\/+$/, '') || API_PREFIX
}

export function dshHome(env = process.env) {
  const fromEnv = String(env.DSH_HOME ?? '').trim()
  return fromEnv || path.join(os.homedir(), '.dsh')
}

export function resolveConfig(raw = {}) {
  const input = raw && typeof raw === 'object' ? raw : {}
  const env = process.env
  return {
    apiPrefix: normalizePrefix(input.apiPrefix),
    instance: String(input.instance ?? env.DSHMU_NAME ?? 'local').trim().slice(0, 64) || 'local',
    label: String(input.label ?? '').slice(0, 80),
    // Development/test override: a TCP fake broker.  In production this is
    // empty and the plugin talks to the api unix socket.
    brokerUrl: String(input.brokerUrl ?? '').trim(),
    // Let Broker choose an existing candidate: legacy instance mount,
    // host-path mount, declared path, or DSHMU_EXT_API_SOCK (if it exists).
    socketPath: String(input.socketPath ?? '').trim(),
    home: dshHome(env),
    requestTimeoutMs: Number.isFinite(input.requestTimeoutMs) && input.requestTimeoutMs > 0
      ? Math.min(Number(input.requestTimeoutMs), 120_000)
      : 30_000,
  }
}

export { normalizePrefix }
