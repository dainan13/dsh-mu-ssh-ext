/**
 * One wire contract, two implementations.
 *
 * This file is the plugin half; `p/common.py` + `p/broker.py` are the broker
 * half, and `docs/protocol.md` is the readable source of truth.  The Python
 * suite (`p/tests/test_broker.py::ContractTest`) fails when the static routes
 * or the limits below drift apart.
 *
 * @module @dsh-mu/dsh-ssh/protocol
 */

export const PLUGIN_ID = '@dsh-mu/dsh-ssh'
export const PLUGIN_VERSION = '2.1.3'
export const API_PREFIX = '/dsh-mu-ssh/v1'

/** Extension name from manifest.json; determines the api socket path. */
export const EXTENSION_NAME = 'ssh'

/**
 * dsh-mu >= 0.39 binds the extension's api socket directory read-only into
 * every instance at `/run/dsh-mu-ext/<extension>/`.  There is no TCP port.
 */
// Platform-created jail socket (host path).  The instance sees this path
// directly on current platforms; older platforms mount the api directory as
// /run/dsh-mu-ext/<name>/, kept as a fallback.  The manifest's absolute socket
// is a declaration only; the actual path is whatever the platform/env says.
// What an instance normally sees (the platform mounts the api directory here).
export const API_SOCKET = `/run/dsh-mu-ext/${EXTENSION_NAME}/api.sock`
// Host / current-platform jail paths that can also be mounted at the same path.
export const HOST_API_SOCKET = `/run/dsh-mu/ext/${EXTENSION_NAME}/api/api.sock`
export const DECLARED_API_SOCKET = `/run/dsh-mu/${EXTENSION_NAME}/api.sock`

export const CAP_EXEC = 'ssh:exec'
export const CAP_TERMINAL = 'ssh:terminal'
export const CAP_TRANSFER = 'ssh:transfer'
export const CAPABILITIES = [CAP_EXEC, CAP_TERMINAL, CAP_TRANSFER]

export const CAP_LABELS = {
  [CAP_EXEC]: '执行命令',
  [CAP_TERMINAL]: '交互终端',
  [CAP_TRANSFER]: '文件传输',
}

/** Static broker routes (the plugin never guesses a port or an address). */
export const ROUTES = {
  health: '/health',
  pair: '/broker/v1/pair',
  whoami: '/broker/v1/whoami',
  resources: '/broker/v1/resources',
  mounts: '/broker/v1/mounts',
}

/** Mount-scoped routes; the mount id comes from P and is never shown as a secret. */
export const MOUNT_ROUTES = {
  exec: mountId => `/broker/v1/mounts/${encodeURIComponent(mountId)}/ssh/exec`,
  terminal: mountId => `/broker/v1/mounts/${encodeURIComponent(mountId)}/ssh/terminal`,
  upload: mountId => `/broker/v1/mounts/${encodeURIComponent(mountId)}/ssh/upload`,
  download: mountId => `/broker/v1/mounts/${encodeURIComponent(mountId)}/ssh/download`,
  tunnel: mountId => `/broker/v1/mounts/${encodeURIComponent(mountId)}/tunnel`,
}

/** Broker error codes the panel translates into a next step. */
export const ERROR_CODES = {
  unauthorized: 'unauthorized',
  noMount: 'no_mount',
  missingSession: 'missing_session',
  approvalRequired: 'approval_required',
  capabilityDenied: 'capability_denied',
  noSuchMount: 'no_such_mount',
  fileExists: 'file_exists',
  fileTooLarge: 'file_too_large',
  timeout: 'timeout',
  unknownResource: 'unknown_resource',
  pairingPending: 'pairing_pending',
  brokerUnreachable: 'broker_unreachable',
}

/** Exact gate copy required by the requirement (§5). */
export const GATE_MESSAGE = '当前会话没有挂载任何 SSH 资源，请让用户在「远端」面板挂载后再试。'
export const GATE_HINT = '打开左侧「远端」面板 → 在「可挂载」里点「挂载」→ 勾选能力并确认。'

/** Tool names; the model-facing surface is exactly these five. */
export const TOOL_NAMES = {
  list: 'mu_ssh_list',
  exec: 'mu_ssh_exec',
  terminal: 'mu_ssh_terminal',
  upload: 'mu_ssh_upload',
  download: 'mu_ssh_download',
}

// Limits mirrored in p/common.py (the Python suite compares the values).
export const FILE_MAX_BYTES = 8388608;
export const EXEC_DEFAULT_TIMEOUT_MS = 30000;
export const EXEC_MAX_TIMEOUT_MS = 600000;
export const EXEC_STDOUT_MAX = 65536;
export const EXEC_STDERR_MAX = 16384;
export const MAX_COMMAND_BYTES = 65536;
export const TERMINAL_WAIT_MAX_MS = 30000;
export const MAX_MOUNTS_PER_INSTANCE = 16;
export const TOKEN_TTL = 43200;
export const PAIR_TTL = 600;
export const MAX_TERMINALS_PER_MOUNT = 4;
export const MAX_BODY_BYTES = 12582912;
export const TERMINAL_BUFFER_MAX = 262144;

export function isCapability(value) {
  return CAPABILITIES.includes(value)
}

export function capsOf(row) {
  return Array.isArray(row?.caps) ? row.caps.filter(isCapability) : []
}

export function describeCapabilities(caps) {
  const list = capsOf({ caps })
  return list.length === 0 ? '无' : list.map(cap => CAP_LABELS[cap] ?? cap).join(' · ')
}
