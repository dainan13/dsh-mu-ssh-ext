/**
 * dsh-mu SSH plugin — the instance half of the cross-end SSH extension.
 *
 * The plugin owns the panel and the model-facing tools; the addresses, the
 * credentials and the audit trail live in the extension's own jail (service
 * P).  Nothing here opens an SSH connection.
 *
 * @module @dsh-mu/dsh-ssh
 */
import { Broker } from './broker.js'
import { resolveConfig } from './config.js'
import { registerPanelApi } from './api.js'
import { registerTools } from './tools.js'
import { revokeSession } from './sessions.js'
import { PLUGIN_ID, PLUGIN_VERSION } from './protocol.js'

export const name = 'dsh-mu-ssh'
export const inject = ['tools', 'agents']

export const VERSION = PLUGIN_VERSION

export function apply(ctx, rawConfig) {
  const config = resolveConfig(rawConfig)
  const broker = new Broker({
    instance: config.instance,
    label: config.label,
    home: config.home,
    env: process.env,
    brokerUrl: config.brokerUrl,
    socketPath: config.socketPath,
    requestTimeoutMs: config.requestTimeoutMs,
    logger: ctx.logger,
  })
  const runtime = { ctx, broker, config, logger: ctx.logger }

  ctx.effect(() => {
    const disposers = []
    try {
      disposers.push(registerTools(ctx, runtime))
      const offDisposed = ctx.on('agent/disposed', payload => {
        const sessionId = payload?.agent?.session?.id
        if (!sessionId) return
        void revokeSession(runtime, String(sessionId), ctx.logger).catch(error => {
          ctx.logger?.debug?.(`dsh-mu-ssh: session cleanup failed: ${error?.code ?? error}`)
        })
      })
      if (typeof offDisposed === 'function') disposers.push(offDisposed)
    } catch (error) {
      for (const dispose of disposers.reverse()) dispose()
      throw error
    }
    return () => {
      for (const dispose of disposers.reverse()) {
        try {
          dispose()
        } catch (error) {
          ctx.logger?.debug?.(`dsh-mu-ssh: dispose failed: ${error?.code ?? error}`)
        }
      }
      broker.reset()
    }
  }, `${PLUGIN_ID}.tools`)

  ctx.inject(['webServer'], child => {
    child.effect(() => {
      const dispose = registerPanelApi(child.webServer, runtime, config)
      return () => dispose?.()
    }, `${PLUGIN_ID}.panel`)
  })

  ctx.logger?.info?.(`${PLUGIN_ID} ${PLUGIN_VERSION}: 远端（SSH）面板与 ssh_* 工具已加载`
    + `（实例 ${config.instance}，api ${config.brokerUrl || config.socketPath}）`)
}
