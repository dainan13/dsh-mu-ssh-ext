/**
 * Session-scoped mount resolution — the gate every tool runs through.
 *
 * Mounts live in P, keyed by session.  A child session inherits its parent's
 * mounts by walking `session.header.parentSession`; when the parent revokes,
 * the child's next resolution simply finds nothing, so revocation is immediate
 * in both directions (docs/18 §4.4).
 *
 * @module @dsh-mu/dsh-ssh/sessions
 */
import {
  ExtensionError, ambiguousMountError, capabilityError, gateError,
} from './errors.js'

const MAX_DEPTH = 8

/**
 * `[sessionId, parent, grandparent, …]`, cycle-safe and bounded.
 * @param {object} ctx cordis context (needs `agents`)
 * @param {string} sessionId
 */
export function sessionChain(ctx, sessionId, depth = MAX_DEPTH) {
  const chain = []
  const seen = new Set()
  let current = sessionId ? String(sessionId) : ''
  while (current && !seen.has(current) && chain.length < depth) {
    seen.add(current)
    chain.push(current)
    const agent = ctx?.agents?.get?.(current)
    current = agent?.session?.header?.parentSession ? String(agent.session.header.parentSession) : ''
  }
  return chain
}

/** Mark each row as own (mounted by this session) or inherited (from a parent). */
export function annotateOwnership(rows, sessionId) {
  return rows.map(row => ({
    ...row,
    own: row.inherited_from === undefined || row.inherited_from === null,
    inherited: row.inherited_from !== undefined && row.inherited_from !== null,
    session: sessionId,
  }))
}

/** Every mount visible to the session: its own plus its ancestors'. */
export async function listMounts(runtime, sessionId) {
  const chain = sessionChain(runtime.ctx, sessionId)
  const rows = await runtime.broker.mounts(sessionId, chain.slice(1))
  return annotateOwnership(rows, sessionId)
}

/**
 * Pick exactly one mount from a candidate set.
 *
 * Resolution is deterministic for a given argument object, which is what lets
 * the pre-execute approval hook and the tool body agree on the same mount.
 */
export function selectMount(rows, { resource, mount } = {}) {
  if (mount) {
    const hit = rows.find(row => row.mount === mount)
    if (!hit) {
      throw new ExtensionError('mount_not_found', `本会话没有挂载 ${mount}`,
        '先调用 mu_ssh_list 查看已挂载资源，再用 resource 指定名字。')
    }
    return hit
  }
  if (resource) {
    const byName = rows.find(row => row.resource === resource)
    if (byName) return byName
    const byLabel = rows.find(row => row.label === resource)
    if (byLabel) return byLabel
    const names = rows.map(row => row.resource).join('、')
    throw new ExtensionError('mount_not_found', `本会话没有挂载资源 ${resource}`,
      names ? `已挂载：${names}。` : '让用户在「远端」面板先挂载它。')
  }
  if (rows.length === 1) return rows[0]
  throw ambiguousMountError(rows)
}

/**
 * The gate: resolve the mount a tool call is allowed to use, or throw the copy
 * required by the requirement.
 */
export async function requireMount(runtime, { sessionId, args = {}, capability }) {
  if (!sessionId) {
    throw new ExtensionError('no_session', 'SSH 工具只能在一个 DSH 会话里使用',
      '先打开或恢复一个会话再调用。')
  }
  const rows = await listMounts(runtime, sessionId)
  if (rows.length === 0) throw gateError()
  const capable = capability
    ? rows.filter(row => Array.isArray(row.caps) && row.caps.includes(capability))
    : rows
  if (capability && capable.length === 0) throw capabilityError(capability, rows)
  return selectMount(capable, args)
}

/** Unmount only what this session itself mounted (children keep nothing behind). */
export async function revokeSession(runtime, sessionId, logger) {
  const chain = sessionChain(runtime.ctx, sessionId)
  const rows = await runtime.broker.mounts(sessionId, chain.slice(1))
  const own = rows.filter(row => row.inherited_from === undefined || row.inherited_from === null)
  for (const row of own) {
    try {
      await runtime.broker.unmount(row.mount)
    } catch (error) {
      logger?.debug?.(`dsh-mu-ssh: unmount ${row.mount} on session end failed: ${error?.code ?? error}`)
    }
  }
  return own.length
}

export { gateError, capabilityError }
