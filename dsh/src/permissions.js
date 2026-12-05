/**
 * DSH permission mode helpers.
 *
 * `danger-full-access` means the host has already granted the agent full
 * access and its approval service no longer asks (an `ask` decision would be
 * turned into a denial).  The extension must not offer a per-command approval
 * switch in that mode; it would be dead UI.
 */
export const FULL_ACCESS_MODE = 'danger-full-access'

export function permissionMode(env = process.env) {
  return String(env?.DSH_PERMISSION_MODE ?? '').trim()
}

export function isFullAccess(env = process.env) {
  return permissionMode(env) === FULL_ACCESS_MODE
}
