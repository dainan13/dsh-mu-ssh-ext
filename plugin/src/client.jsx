/**
 * The 「远端（dsh-mu）」 panel — the only place a mount is created or removed.
 *
 * UX rules from docs/18 §4.6: show what the current session has mounted first,
 * then what is mountable; every mutation is button → dialog → confirm; no
 * address, port, username or token ever reaches this UI.
 *
 * @module @dsh-mu/dsh-ssh/client
 */
import React, { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Button, Checkbox, Modal, Switch, Tag } from '@deepseek-ai/dsh-client-ui-primitives'
import { API_PREFIX, CAP_LABELS, CAPABILITIES } from './protocol.js'
import cssText from './client.css'

const PLUGIN_ID = '@dsh-mu/dsh-ssh'
const STYLE_ID = `${PLUGIN_ID}/client`
// Browser routes are document-relative (the shell may serve the app under a path).
const API_BASE = API_PREFIX.replace(/^\//, '')

export const inject = ['slots']

export function apply(ctx) {
  ctx.effect(() => installStyles(), `${PLUGIN_ID}: styles`)
  // The session header's action list is the only entry point: mounted resources
  // render as chips next to the title, with a (+) that opens the drawer.  The
  // header is above the 对话/轨迹 tabs and is per-session, so no sidebar item.
  ctx.slots.inject('conversation.session.header.actions', () => ctx.slots.register({
    name: 'conversation.session.header.actions',
    id: 'dsh-mu-ssh',
    // Rightmost left-aligned header action: mode (agent preset) is -10,
    // background jobs is 20, subagent is -30; keep ours after all of them.
    order: 1000,
  }, props => <RemoteHeaderActions {...props} />))
}

function installStyles() {
  if (document.getElementById(STYLE_ID)) return () => {}
  const style = document.createElement('style')
  style.id = STYLE_ID
  style.textContent = cssText
  document.head.appendChild(style)
  return () => style.remove()
}

// ------------------------------------------------------------------- helpers
function currentSessionId(snapshot) {
  const byId = snapshot?.byId ?? {}
  for (const [id, row] of Object.entries(byId)) {
    if ((row?.retainedBy?.mainView ?? 0) > 0) return String(id)
  }
  return snapshot?.current ? String(snapshot.current) : undefined
}

async function apiRequest(path, init) {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  const doc = await response.json().catch(() => ({}))
  if (!response.ok) {
    const fault = doc?.error ?? {}
    const error = new Error(fault.message ?? `请求失败（${response.status}）`)
    error.code = fault.code
    error.hint = fault.hint
    throw error
  }
  return doc
}

function faultLine(error) {
  if (!error) return ''
  return error.hint ? `${error.message}。${error.hint}` : String(error.message ?? error)
}

function ServerGlyph() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <rect x="2.2" y="2.6" width="11.6" height="4.4" rx="1.2" fill="none" stroke="currentColor" strokeWidth="1.1" />
      <rect x="2.2" y="9" width="11.6" height="4.4" rx="1.2" fill="none" stroke="currentColor" strokeWidth="1.1" />
      <circle cx="4.7" cy="4.8" r="0.75" fill="currentColor" />
      <circle cx="4.7" cy="11.2" r="0.75" fill="currentColor" />
    </svg>
  )
}

// --------------------------------------------------------------- header entry
function RemoteHeaderActions(props) {
  if (typeof props?.useSessions !== 'function') return null
  return <RemoteHeaderLive {...props} />
}

function RemoteHeaderLive(props) {
  const sessionId = props.useSessions(snapshot => currentSessionId(snapshot))
  const [state, setState] = useState(null)
  const [open, setOpen] = useState(false)
  const [focusMount, setFocusMount] = useState(false)
  const [overflow, setOverflow] = useState(false)
  const chipsRef = useRef(null)
  const alive = useRef(true)

  const load = useCallback(async () => {
    if (!sessionId) {
      setState(null)
      return
    }
    try {
      const doc = await apiRequest(`/state?session=${encodeURIComponent(sessionId)}`)
      if (alive.current) setState(doc)
    } catch {
      // The drawer owns fault reporting; the header keeps the last known chips.
    }
  }, [sessionId])

  useEffect(() => {
    alive.current = true
    void load()
    const timer = setInterval(() => { void load() }, 5000)
    return () => {
      alive.current = false
      clearInterval(timer)
    }
  }, [load])

  const mounts = Array.isArray(state?.mounts) ? state.mounts : []
  const signature = mounts.map(row => `${row.mount}:${row.label ?? row.resource}`).join('|')
  const measure = useCallback(() => {
    const element = chipsRef.current
    if (element) setOverflow(element.scrollWidth > element.clientWidth + 1)
  }, [])

  useEffect(() => {
    measure()
    const element = chipsRef.current
    if (!element) return undefined
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null
    observer?.observe(element)
    window.addEventListener('resize', measure)
    const timer = setTimeout(measure, 50)
    return () => {
      observer?.disconnect()
      window.removeEventListener('resize', measure)
      clearTimeout(timer)
    }
  }, [measure, signature])

  const openPanel = focus => {
    setFocusMount(focus)
    setOpen(true)
  }

  return (
    <>
      <div className={`mus-hd${mounts.length === 0 ? ' is-empty' : ''}`}>
        {mounts.length > 0 && (
          <div className="mus-hd-chips" ref={chipsRef}>
            {mounts.map(row => (
              <button
                key={row.mount}
                type="button"
                className={`mus-hd-chip${row.own === false ? ' is-inherited' : ''}`}
                title={`${row.label ?? row.resource} · ${row.resource}${row.own === false ? '（继承自父会话）' : ''}`}
                onClick={() => openPanel(false)}
              >
                <span className="mus-hd-glyph"><ServerGlyph /></span>
                <span className="mus-hd-name">{row.label ?? row.resource}</span>
              </button>
            ))}
          </div>
        )}
        {mounts.length > 0 && overflow && (
          <button
            type="button"
            className="mus-hd-more"
            title="还有更多已挂载资源，打开面板查看"
            aria-label="还有更多已挂载资源"
            onClick={() => openPanel(false)}
          >
            …
          </button>
        )}
        {mounts.length === 0 ? (
          <button
            type="button"
            className="mus-hd-add is-empty"
            title="远端（dsh-mu）：挂载资源"
            aria-label="远端（dsh-mu）：挂载资源"
            onClick={() => openPanel(true)}
          >
            <ServerGlyph />
            <span>远端（mu）</span>
            <span className="mus-hd-plus">+</span>
          </button>
        ) : (
          <button
            type="button"
            className="mus-hd-add"
            title="挂载 SSH 资源"
            aria-label="挂载 SSH 资源"
            onClick={() => openPanel(true)}
          >
            +
          </button>
        )}
      </div>
      {open && createPortal(
        <RemotePanel
          sessionId={sessionId}
          focusMount={focusMount}
          onClose={() => setOpen(false)}
          onChanged={() => { void load() }}
        />,
        document.body,
      )}
    </>
  )
}

// -------------------------------------------------------------------- panel
function RemotePanel({ sessionId, onClose, focusMount = false, onChanged }) {
  const [state, setState] = useState(null)
  const [fault, setFault] = useState(null)
  const [busy, setBusy] = useState('')
  const [draft, setDraft] = useState(null)
  const [confirming, setConfirming] = useState(null)
  const mountablesRef = useRef(null)
  const alive = useRef(true)
  const dialogOpen = useRef(false)
  dialogOpen.current = draft !== null || confirming !== null

  const load = useCallback(async () => {
    try {
      const query = sessionId ? `?session=${encodeURIComponent(sessionId)}` : ''
      const doc = await apiRequest(`/state${query}`)
      if (alive.current) {
        setState(doc)
        setFault(null)
      }
    } catch (error) {
      if (alive.current) setFault(error)
    }
  }, [sessionId])

  useEffect(() => {
    alive.current = true
    void load()
    const timer = setInterval(() => { void load() }, 3000)
    const onKey = event => {
      if (event.key === 'Escape' && !dialogOpen.current) onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => {
      alive.current = false
      clearInterval(timer)
      document.removeEventListener('keydown', onKey)
    }
  }, [load, onClose])

  const recheck = async () => {
    setBusy('recheck')
    try {
      const doc = await apiRequest('/pair', { method: 'POST', body: '{}' })
      if (alive.current) {
        setState(doc)
        setFault(null)
      }
    } catch (error) {
      if (alive.current) setFault(error)
    } finally {
      if (alive.current) setBusy('')
    }
  }

  const submitMount = async ({ resource, caps }) => {
    setBusy('mount')
    try {
      await apiRequest('/mounts', {
        method: 'POST',
        body: JSON.stringify({ session: sessionId, resource, caps }),
      })
      setDraft(null)
      await load()
      onChanged?.()
    } catch (error) {
      setFault(error)
    } finally {
      if (alive.current) setBusy('')
    }
  }

  const submitUnmount = async () => {
    if (!confirming) return
    setBusy('unmount')
    try {
      await apiRequest(`/mounts/${encodeURIComponent(confirming.mount)}?session=${encodeURIComponent(sessionId ?? '')}`,
        { method: 'DELETE' })
      setConfirming(null)
      await load()
      onChanged?.()
    } catch (error) {
      setFault(error)
    } finally {
      if (alive.current) setBusy('')
    }
  }

  const toggleApproval = async (row, next) => {
    if (row.own === false || !approvalAvailable) return
    setBusy(`approval:${row.mount}`)
    try {
      await apiRequest(`/mounts/${encodeURIComponent(row.mount)}/approval?session=${encodeURIComponent(sessionId ?? '')}`,
        { method: 'POST', body: JSON.stringify({ approval: next }) })
      await load()
      onChanged?.()
    } catch (error) {
      setFault(error)
    } finally {
      if (alive.current) setBusy('')
    }
  }

  useEffect(() => {
    if (!focusMount || state === null) return undefined
    const timer = setTimeout(() => {
      const node = mountablesRef.current
      if (node && typeof node.scrollIntoView === 'function') {
        node.scrollIntoView({ block: 'start', behavior: 'smooth' })
      }
    }, 60)
    return () => clearTimeout(timer)
  }, [focusMount, state])

  const broker = state?.broker
  const approvalAvailable = state?.approvalAvailable !== false
  const pairing = broker?.pairing
  const mounts = Array.isArray(state?.mounts) ? state.mounts : []
  const resources = Array.isArray(state?.resources) ? state.resources : []
  const mountedNames = new Set(mounts.map(row => row.resource))
  const mountable = resources.filter(row => !mountedNames.has(row.resource))

  const header = (
    <header className="mus-head">
      <div className="mus-head-copy">
        <h2>远端（dsh-mu）</h2>
        <p>
          实例 {state?.instance ?? '…'}
          {sessionId ? ' · 当前会话' : ' · 还没打开会话'}
        </p>
      </div>
      <button type="button" className="mus-icon-button" aria-label="关闭" title="关闭" onClick={onClose}>
        <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
          <path d="M3 3l8 8M11 3l-8 8" stroke="currentColor" strokeWidth="1.4" fill="none" strokeLinecap="round" />
        </svg>
      </button>
    </header>
  )

  return createPortal(
    <div className="mus-layer">
      <button type="button" className="mus-scrim" aria-label="关闭面板" onClick={onClose} />
      <aside className="mus-drawer" role="dialog" aria-modal="true" aria-label="远端（dsh-mu）">
        {header}
        <div className="mus-body">
          {fault && (
            <div className="mus-alert is-error" role="alert">
              <strong>这次操作没有完成</strong>
              <p>{faultLine(fault)}</p>
            </div>
          )}

          {state === null && !fault && <p className="mus-muted">正在读取扩展状态…</p>}

          {broker && broker.connected === false && (
            <div className="mus-alert" role="status">
              <strong>{pairing ? '等待管理员批准' : '扩展服务暂不可用'}</strong>
              {pairing && (
                <>
                  <p className="mus-code" aria-label="配对码">{pairing.user_code ?? '……'}</p>
                  <p>
                    把配对码告诉管理员，在扩展配置页点「批准」。
                    实例 <code>{state?.instance}</code> 只申请一次接入，批准后本实例的会话就能挂载资源。
                  </p>
                </>
              )}
              {!pairing && <p>{faultLine(broker)}</p>}
              <div className="mus-row-actions">
                <Button variant="outline" size="sm" disabled={busy !== ''} onClick={() => { void recheck() }}>
                  重新检测
                </Button>
              </div>
            </div>
          )}

          {broker && broker.connected === true && (
            <>
              <section className="mus-section" aria-label="当前会话已挂载">
                <div className="mus-section-head">
                  <h3>当前会话已挂载</h3>
                  <span className="mus-count">{mounts.length}</span>
                </div>
                {!sessionId && <p className="mus-muted">先打开一个会话，再来挂载资源。</p>}
                {sessionId && mounts.length === 0 && (
                  <p className="mus-muted">还没有挂载资源。从下面的「可挂载」里挑一个。</p>
                )}
                <ul className="mus-list">
                  {mounts.map(row => (
                    <li key={row.mount} className="mus-card">
                      <div className="mus-card-copy">
                        <strong>{row.label ?? row.resource}</strong>
                        <small>{row.resource}</small>
                        <div className="mus-tags">
                          {row.caps.map(cap => (
                            <Tag key={cap} tone="neutral">{CAP_LABELS[cap] ?? cap}</Tag>
                          ))}
                          {row.approval === true && approvalAvailable && <Tag tone="warning">每条命令需确认</Tag>}
                          {row.own === false && <Tag tone="info">继承自父会话</Tag>}
                        </div>
                      </div>
                      {row.own !== false && (
                        <div className="mus-card-actions">
                          {approvalAvailable ? (
                            <Switch
                              checked={row.approval === true}
                              onChange={next => { void toggleApproval(row, next) }}
                              label="每条命令需确认"
                              disabled={busy !== ''}
                            />
                          ) : (
                            <Switch
                              checked={false}
                              onChange={() => {}}
                              label="每条命令需确认"
                              disabled
                              title="DSH_PERMISSION_MODE=danger-full-access"
                            />
                          )}
                          <Button
                            variant="ghost"
                            size="sm"
                            disabled={busy !== ''}
                            onClick={() => setConfirming(row)}
                          >
                            卸载
                          </Button>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              </section>

              <section className="mus-section" aria-label="可挂载" ref={mountablesRef}>
                <div className="mus-section-head">
                  <h3>可挂载</h3>
                  <span className="mus-count">{mountable.length}</span>
                </div>
                {mountable.length === 0 && (
                  <p className="mus-muted">
                    {resources.length === 0
                      ? '还没有分配给你的资源，请联系管理员在扩展配置页添加。'
                      : '可挂载的资源都已经挂载到本会话了。'}
                  </p>
                )}
                <ul className="mus-list">
                  {mountable.map(row => (
                    <li key={row.resource} className="mus-card">
                      <div className="mus-card-copy">
                        <strong>{row.label ?? row.resource}</strong>
                        <small>{row.resource}</small>
                        <div className="mus-tags">
                          {row.caps.map(cap => (
                            <Tag key={cap} tone="neutral">{CAP_LABELS[cap] ?? cap}</Tag>
                          ))}
                        </div>
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={!sessionId || busy !== ''}
                        onClick={() => setDraft(row)}
                      >
                        挂载
                      </Button>
                    </li>
                  ))}
                </ul>
              </section>
            </>
          )}
        </div>
        <footer className="mus-foot">
          主机由平台分配；本面板不显示地址与凭据。
        </footer>

        <MountDialog
          draft={draft}
          busy={busy === 'mount'}
          onCancel={() => setDraft(null)}
          onConfirm={submitMount}
        />
        <Modal
          open={confirming !== null}
          onClose={() => setConfirming(null)}
          title="卸载资源"
          closeLabel="关闭"
          description={confirming
            ? `卸载「${confirming.label ?? confirming.resource}」后，本会话（含子会话）立即不能再使用它。`
            : ''}
          footer={(
            <div className="mus-dialog-actions">
              <Button variant="ghost" size="md" onClick={() => setConfirming(null)}>取消</Button>
              <Button variant="primary" size="md" disabled={busy !== ''} onClick={() => { void submitUnmount() }}>
                卸载
              </Button>
            </div>
          )}
        >
          <p className="mus-muted">需要重新使用时，再挂载一次即可。</p>
        </Modal>
      </aside>
    </div>,
    document.body,
  )
}

function MountDialog({ draft, busy, onCancel, onConfirm }) {
  const allowed = Array.isArray(draft?.caps) ? draft.caps.filter(cap => CAPABILITIES.includes(cap)) : []
  const [caps, setCaps] = useState([])

  useEffect(() => {
    if (draft) setCaps(allowed)
    // `allowed` derives from `draft`; resetting per draft is the intent.
  }, [draft])

  if (!draft) return null
  const toggle = (cap, next) => {
    setCaps(current => (next ? [...new Set([...current, cap])] : current.filter(item => item !== cap)))
  }
  return (
    <Modal
      open
      onClose={onCancel}
      title="挂载资源"
      closeLabel="关闭"
      description={`本次会话可以在这个资源上做什么。随时可以在面板卸载。`}
      footer={(
        <div className="mus-dialog-actions">
          <Button variant="ghost" size="md" onClick={onCancel}>取消</Button>
          <Button
            variant="primary"
            size="md"
            disabled={busy || caps.length === 0}
            onClick={() => onConfirm({ resource: draft.resource, caps })}
          >
            挂载
          </Button>
        </div>
      )}
    >
      <div className="mus-dialog-body">
        <p className="mus-dialog-target">{draft.label ?? draft.resource}</p>
        <fieldset className="mus-fieldset">
          <legend>能力</legend>
          {allowed.length === 0 && <p className="mus-muted">这个资源没有可用的能力，请联系管理员。</p>}
          {allowed.map(cap => (
            <Checkbox
              key={cap}
              checked={caps.includes(cap)}
              onChange={next => toggle(cap, next)}
              label={CAP_LABELS[cap] ?? cap}
            />
          ))}
        </fieldset>
        <p className="mus-muted">
          挂载后可在资源卡片上随时开关「每条命令需确认」，不需要重新挂载。
          文件传输单次上限 8 MiB。
        </p>
      </div>
    </Modal>
  )
}
