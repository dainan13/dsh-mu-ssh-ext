#!/usr/bin/env node
/**
 * Smoke-test the extension's admin page for ext-ui v1.
 *
 * The page must:
 *   - use relative admin API calls under /ext/<name>/ (no absolute /admin/api),
 *   - follow the host protocol (ready/init/navigate) and render only ?page=,
 *   - use /mu-static/ext-kit/1.css and no local theme tokens.
 *
 *   node scripts/test-admin-page.mjs
 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const require = createRequire(path.join(root, 'dsh', 'package.json'))
const { JSDOM } = require('jsdom')

const ORIGIN = 'http://192.168.13.61'
const SRC = '/ext/ssh/'
const html = readFileSync(path.join(root, 'admin', 'index.html'), 'utf8')

const STATE = {
  version: '2.1.4',
  resources: [{
    id: 'docker-a', address: '10.0.0.5:22', user: 'root',
    caps: ['ssh:exec', 'ssh:terminal'], owner: '*', allow: [], note: 'dockerA',
    has_key: true, key_fingerprint: 'SHA256:test', key_type: 'ed25519',
    key_origin: 'dsh-mu', key_created_at: 1700000000, key_comment: 'dsh-mu:docker-a:1700000000',
    tunnels: [],
  }],
  pairs: [{ pair: 'p-1', code: 'ABC234', instance: 'bob', label: 'acceptance', expires: 0 }],
  instances: [{ instance: 'bob', user: 'bob', trusted: true, tokens: 1, approved_at: 0 }],
  mounts: [],
  audit: [{ ts: 1700000000, kind: 'ssh.exec', instance: 'bob', session: 's-1',
    resource: 'docker-a', mount: 'm-1', exit: 0, ok: true }],
  health: { ok: true, service: 'dsh-mu-ssh-p', version: '2.1.4', uptime_s: 12,
    resources: 1, mounts: 0, problems: [] },
  ssh: { binary: 'ssh', known_hosts: true },
  data_dir: '/var/lib/ext',
  sockets: { api: '/run/dsh-mu-ext/api/api.sock', admin: '/run/dsh-mu-ext/admin/admin.sock' },
}

const failures = []
const check = (condition, message) => { if (!condition) failures.push(message) }

async function boot(search = '') {
  const calls = []
  const dom = new JSDOM(html, {
    url: `${ORIGIN}${SRC}${search}`,
    runScripts: 'dangerously',
    pretendToBeVisual: true,
    beforeParse(window) {
      window.fetch = async (input, init = {}) => {
        calls.push(String(input))
        const doc = String(init.method || 'GET').toUpperCase() === 'POST' ? { ok: true } : STATE
        return { ok: true, status: 200, json: async () => doc }
      }
    },
  })
  await new Promise(resolve => setTimeout(resolve, 100))
  return { dom, window: dom.window, calls }
}

// The page itself has no local token block and links the hosted kit.
check(html.includes('/mu-static/ext-kit/1.css'), 'links the hosted ext-kit stylesheet')
check(!html.includes(':root {'), 'no local :root token block')
check(!html.includes('--bg:'), 'no local colour tokens')
check(!html.includes('height:100vh'), 'no 100vh layout')
check(!html.includes('overflow:hidden'), 'no overflow:hidden lock (body or content)')
check(!html.includes('position:absolute'), 'no absolute-positioned modal')
check(!/<form\b/i.test(html), 'no <form> (buttons must not submit/reload the iframe)')
check(!/type=["']submit/i.test(html), 'no submit buttons')
check(!/document\.body\.style|\.body\.style\.overflow/.test(html), 'does not touch body overflow')
const buttons = [...html.matchAll(/<button\b[^>]*>/gi)].map(match => match[0])
check(buttons.length > 0 && buttons.every(tag => /type=/.test(tag)), 'every button has type="button"')
check(!html.includes('admin-token') && !html.includes('X-DSHMU-Admin'), 'no admin token UI')
check(!html.includes("fetch('/"), 'no root-absolute fetch literal')

// 1) default page = resources, relative admin API.
{
  const { window, calls } = await boot('?theme=dark&kit=1')
  const first = calls[0] ?? ''
  check(first === 'admin/api/state', `state must be relative, got ${first}`)
  check(new URL(first, `${ORIGIN}${SRC}`).href === `${ORIGIN}${SRC}admin/api/state`,
    `state must resolve under /ext/ssh/, got ${new URL(first, `${ORIGIN}${SRC}`).href}`)
  check(first.startsWith('admin/api/'), 'state must not be root-absolute')
  const body = window.document.body.textContent
  check(body.includes('docker-a'), 'resource id renders on the default page')
  check(body.includes('10.0.0.5:22'), 'address renders for the administrator')
  check(body.includes('SHA256:test'), 'key fingerprint renders')
  check(window.document.documentElement.getAttribute('data-theme') === 'dark', 'URL theme applies')
  window.close()
}

// 1b) resource save closes the busy modal (regression: closeDialog was blocked).
{
  const { window, calls } = await boot('?page=resources')
  const document = window.document
  document.querySelector('[data-act="add"]').click()
  document.querySelector('#f-id').value = 'new-resource'
  document.querySelector('#f-address').value = '10.0.0.6:22'
  document.querySelector('#dialog-save').click()
  await new Promise(resolve => setTimeout(resolve, 120))
  check(calls.includes('admin/api/resource'), 'resource save posts to admin/api/resource')
  check(document.querySelector('#dialog').innerHTML === '', 'save closes the modal')
  check(document.querySelector('#scrim').style.display === 'none', 'save hides the scrim')
  window.close()
}

// 2) deep links render only their page.
{
  const { window } = await boot('?page=access')
  const body = window.document.body.textContent
  check(body.includes('bob'), '?page=access renders the auto-admitted instance')
  check(!body.includes('ABC234'), '?page=access no longer shows pairing codes')
  check(body.includes('bob'), '?page=access renders the instance')
  check(!body.includes('ssh.exec'), 'access page does not render audit rows')
  window.close()
}
{
  const { window } = await boot('?page=audit')
  const body = window.document.body.textContent
  check(body.includes('ssh.exec'), '?page=audit renders audit rows')
  window.close()
}
{
  const { window } = await boot('?page=doctor')
  const body = window.document.body.textContent
  check(body.includes('/run/dsh-mu-ext/api/api.sock'), 'doctor renders the api socket')
  check(body.includes('自检'), 'doctor page renders')
  window.close()
}

// 3) host init/navigate: theme and page switch without reload.
{
  const { window } = await boot('?page=resources')
  window.dispatchEvent(new window.MessageEvent('message', {
    origin: ORIGIN,
    data: { type: 'dshmu:init', kit: 1, theme: 'light', page: 'access', user: { name: 'alice' } },
  }))
  await new Promise(resolve => setTimeout(resolve, 20))
  check(window.document.documentElement.getAttribute('data-theme') === 'light', 'init switches theme')
  check(window.document.body.textContent.includes('bob'), 'init switches page')
  window.dispatchEvent(new window.MessageEvent('message', {
    origin: ORIGIN,
    data: { type: 'dshmu:navigate', page: 'audit' },
  }))
  await new Promise(resolve => setTimeout(resolve, 20))
  check(window.document.body.textContent.includes('ssh.exec'), 'navigate switches page')
  window.close()
}

if (failures.length > 0) {
  console.error('admin page smoke test FAILED:')
  for (const failure of failures) console.error(`  - ${failure}`)
  process.exit(1)
}
console.log('admin page smoke test OK (ext-ui v1: kit, deep links, host init/theme/navigate)')
