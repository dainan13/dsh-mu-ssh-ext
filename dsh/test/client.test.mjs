import test from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import vm from 'node:vm'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

async function load(name) {
  try {
    return await import(name)
  } catch {
    return null
  }
}

const esbuild = await load('esbuild')
const React = (await load('react'))?.default ?? null
const jsxRuntime = await load('react/jsx-runtime')
const ReactDOM = await load('react-dom')
const ReactDOMClient = await load('react-dom/client')
const jsdomMod = await load('jsdom')

const skip = !(React && jsxRuntime && ReactDOM && ReactDOMClient && jsdomMod)
  ? 'dev dependencies (react, react-dom, jsdom) are not installed'
  : false

function primitivesStub() {
  const h = React.createElement
  const Button = ({ children, ...rest }) => h('button', { type: 'button', ...rest }, children)
  const Modal = ({ open, children }) => (open ? h('div', { className: 'stub-modal' }, children) : null)
  const Switch = ({ checked, onChange, label }) => h('label', null,
    h('input', {
      type: 'checkbox', checked, onChange: event => onChange?.(event.target.checked), 'aria-label': label,
    }), label)
  const Checkbox = ({ checked, onChange, label }) => h('label', null,
    h('input', {
      type: 'checkbox', checked, onChange: event => onChange?.(event.target.checked),
    }), label)
  const Tag = ({ children }) => h('span', { className: 'stub-tag' }, children)
  return { Button, Modal, Switch, Checkbox, Tag }
}

test('the built client bundle loads, registers the panel slot and renders', { skip }, async (t) => {
  if (esbuild) execFileSync(process.execPath, ['build.mjs'], { cwd: root, stdio: 'ignore' })
  // The panel polls while open; updates land outside act() by design.
  const originalError = console.error
  console.error = (...args) => {
    if (String(args[0]).includes('not wrapped in act')) return
    originalError(...args)
  }
  t.after(() => { console.error = originalError })
  const code = readFileSync(path.join(root, 'lib', 'client.js'), 'utf8')

  const { JSDOM } = jsdomMod
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'http://127.0.0.1:3080/', pretendToBeVisual: true,
  })
  const { window } = dom
  const globals = {
    window, document: window.document, navigator: window.navigator,
    HTMLElement: window.HTMLElement, Element: window.Element, Node: window.Node,
    getComputedStyle: window.getComputedStyle, requestAnimationFrame: window.requestAnimationFrame,
    cancelAnimationFrame: window.cancelAnimationFrame, IS_REACT_ACT_ENVIRONMENT: true,
  }
  for (const [key, value] of Object.entries(globals)) {
    Object.defineProperty(globalThis, key, { value, configurable: true, writable: true })
  }

  const state = {
    instance: 'instance-a',
    session: 's-1',
    broker: { connected: true, instance: 'instance-a', user: 'alice' },
    mounts: [{
      mount: 'm-1', resource: 'docker-a', label: 'dockerA', caps: ['ssh:exec', 'ssh:terminal'],
      approval: true, own: true, expires_in: 3600,
    }],
    resources: [
      { resource: 'docker-a', label: 'dockerA', caps: ['ssh:exec', 'ssh:terminal'] },
      { resource: 'db-prod', label: 'db-prod', caps: ['ssh:exec'] },
    ],
    limits: { fileMaxBytes: 8388608, execDefaultTimeoutMs: 30000 },
  }
  const fetchCalls = []
  const fetchStub = async (input, init) => {
    fetchCalls.push({ url: String(input), init })
    if (String(input).includes('/state')) {
      return { ok: true, status: 200, json: async () => state }
    }
    return { ok: true, status: 200, json: async () => ({}) }
  }

  const sandbox = {
    window, document: window.document, console, setTimeout, clearTimeout,
    setInterval, clearInterval, fetch: fetchStub, URL, AbortController, TextEncoder, TextDecoder,
    queueMicrotask, process,
  }
  sandbox.globalThis = sandbox
  let registration = null
  window.__ModuleLoader__ = {
    load(reg) { registration = reg },
  }
  vm.createContext(sandbox)
  vm.runInContext(code, sandbox, { filename: 'lib/client.js' })
  assert.ok(registration, 'bundle must register a factory')
  assert.equal(registration.id, '@dsh-mu/dsh-ssh')

  const requireStub = specifier => {
    if (specifier === 'react') return React
    if (specifier === 'react/jsx-runtime') return jsxRuntime
    if (specifier === 'react-dom') return ReactDOM
    if (specifier === '@deepseek-ai/dsh-client-ui-primitives') return primitivesStub()
    throw new Error(`unexpected require in client bundle: ${specifier}`)
  }
  const client = registration.factory(requireStub)
  assert.equal(typeof client.apply, 'function')
  assert.equal(Array.from(client.inject).join(','), 'slots')

  const effects = []
  let slot = null
  let injected = null
  const ctx = {
    effect(callback) { effects.push(callback()) },
    slots: {
      inject(name, callback) { injected = name; callback() },
      register(options, component) { slot = { options, component }; return () => {} },
    },
  }
  client.apply(ctx)
  assert.equal(injected, 'conversation.session.header.actions')
  assert.equal(slot.options.name, 'conversation.session.header.actions')
  assert.equal(slot.options.id, 'dsh-mu-ssh')
  assert.ok(slot.options.order > 20, 'chips sit after mode (-10) and jobs (20)')
  assert.equal(typeof slot.component, 'function')
  assert.ok(window.document.getElementById('@dsh-mu/dsh-ssh/client'), 'styles are installed')

  const sessionSnapshot = { ids: ['s-1'], byId: { 's-1': { retainedBy: { mainView: 1 } } } }
  const Wrapped = () => React.createElement(slot.component, {
    wide: true,
    useSessions: selector => selector(sessionSnapshot),
  })
  const container = window.document.createElement('div')
  window.document.body.appendChild(container)
  const reactRoot = ReactDOMClient.createRoot(container)
  const act = typeof React.act === 'function' ? React.act : async callback => { await callback() }
  await act(async () => {
    reactRoot.render(React.createElement(Wrapped))
    await new Promise(resolve => setTimeout(resolve, 40))
  })

  const chip = window.document.querySelector('.mus-hd-chip')
  assert.ok(chip, 'mounted resource chip renders in the session header')
  assert.match(chip.textContent, /dockerA/)
  assert.equal(window.document.querySelector('.mus-entry'), null, 'sidebar entry is gone')
  const add = window.document.querySelector('.mus-hd-add')
  assert.ok(add, 'the (+) button renders')
  assert.match(add.getAttribute('aria-label'), /挂载 SSH 资源/)

  await act(async () => {
    add.dispatchEvent(new window.MouseEvent('click', { bubbles: true }))
    await new Promise(resolve => setTimeout(resolve, 80))
  })

  const text = window.document.body.textContent
  assert.match(text, /远端（dsh-mu）/)
  assert.match(text, /实例 instance-a/)
  assert.match(text, /当前会话已挂载/)
  assert.match(text, /dockerA/)
  assert.match(text, /每条命令需确认/)
  assert.match(text, /可挂载/)
  assert.equal(text.includes('10.1.2.3'), false, 'panel must not show an address')
  assert.equal(text.includes('m-1'), false, 'panel must not show a mount token')
  assert.ok(fetchCalls.some(call => call.url.includes('/state?session=s-1')))

  reactRoot.unmount()
  for (const dispose of effects) if (typeof dispose === 'function') dispose()
  window.close()
})
