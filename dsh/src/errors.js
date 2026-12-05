/**
 * Typed failures for the SSH extension plugin.
 *
 * Every message is short, Chinese, and carries a `hint` that names the next
 * concrete step (docs/18 §4.5).  `code` mirrors `p/common.py` error codes so the
 * panel, the model-facing tool error and the broker log all agree.
 *
 * @module @dsh-mu/dsh-ssh/errors
 */
import { GATE_HINT, GATE_MESSAGE } from './protocol.js'

export class ExtensionError extends Error {
  /**
   * @param {string} code stable machine code shared with P
   * @param {string} message short Chinese sentence, no exclamation mark
   * @param {string} [hint] the next step a human or the model can take
   * @param {object} [extra] additional JSON-safe fields for the panel
   */
  constructor(code, message, hint = '', extra = {}) {
    super(message)
    this.name = 'ExtensionError'
    this.code = code
    this.hint = hint
    this.extra = extra
  }

  toPayload() {
    return { error: { code: this.code, message: this.message, hint: this.hint, ...this.extra } }
  }

  /** Model-facing text: the sentence plus the next step, never a stack trace. */
  toToolError() {
    return this.hint ? `${this.message} ${this.hint}` : this.message
  }
}

export function isExtensionError(value) {
  return value instanceof ExtensionError
}

export function asExtensionError(value) {
  if (value instanceof ExtensionError) return value
  const message = value instanceof Error ? value.message : String(value)
  return new ExtensionError('internal', message || '扩展内部错误', '看实例日志里的 dsh-mu-ssh 前缀')
}

/** A pairing request exists but a human has not approved it yet. */
export class PairingPending extends ExtensionError {
  constructor(pair) {
    super('pairing_pending', '本实例还没得到扩展授权，正在等待管理员批准配对码',
      '在扩展配置页批准配对码，或在「远端」面板点「重新检测」', {
        pair: pair?.pair ?? null,
        user_code: pair?.user_code ?? null,
        expires_in: pair?.expires_in ?? null,
      })
    this.name = 'PairingPending'
    this.pair = pair ?? null
  }
}

export function gateError() {
  return new ExtensionError('no_mount', GATE_MESSAGE, GATE_HINT)
}

export function ambiguousMountError(resources) {
  const names = resources.map(row => row.label && row.label !== row.resource
    ? `${row.resource}（${row.label}）` : row.resource).join('、')
  return new ExtensionError('mount_ambiguous',
    `本会话挂载了多个 SSH 资源：${names}`,
    '在参数里加 resource 指定要用哪一个（名字见 mu_ssh_list）。')
}

export function capabilityError(capability, rows) {
  const names = rows.map(row => row.resource).join('、')
  return new ExtensionError('capability_missing',
    `本会话挂载的资源都没有「${capability}」能力`,
    names ? `已挂载：${names}。让用户在「远端」面板重新挂载并勾选对应能力。`
      : '让用户在「远端」面板挂载资源并勾选对应能力。')
}

/** The api unix socket is missing/refused (extension stopped, or stale instance). */
export function socketUnreachableError(detail = '') {
  return new ExtensionError('broker_unreachable', '连不上扩展的 api socket',
    '确认 `dsh-muctl ext status ssh` 里服务在跑；装/升级扩展后必须重启本实例'
      + '（api.sock 在实例启动时绑定）' + (detail ? `（${detail}）` : ''))
}

export function unreachableError(detail = '') {
  return new ExtensionError('broker_unreachable',
    '连不上扩展服务（dsh-mu-ssh 服务 P）',
    '请管理员在后台「扩展」页确认 ssh 扩展是 running，或运行 dsh-muctl ext status ssh'
      + (detail ? `（${detail}）` : ''))
}
