import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { mkdtemp } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { Broker } from '../src/broker.js'
import { registerPanelApi } from '../src/api.js'
import { fakeAgent, fakeContext } from './harness.mjs'
import { createFakeBroker } from '../../scripts/broker-fake.mjs'

async function setup({ pair = 'approved', token = true } = {}) {
  const fake = await createFakeBroker({ pair })
  const home = await mkdtemp(path.join(os.tmpdir(), 'dsh-mu-ssh-api-'))
  const broker = new Broker({
    instance: 'instance-a', home, env: token ? { DSHMU_BROKER_TOKEN: fake.token } : {},
    brokerUrl: fake.url,
  })
  const agents = new Map([
    ['s-a', fakeAgent('s-a')],
    ['s-parent', fakeAgent('s-parent')],
    ['s-child', fakeAgent('s-child', { parentSession: 's-parent' })],
  ])
  const { ctx } = fakeContext({ agents })
  const config = { instance: 'instance-a', apiPrefix: '/dsh-mu-ssh/v1', home }
  const runtime = { ctx, broker, config, logger: ctx.logger }
  let route
  const webServer = {
    register(definition) { route = definition; return () => { route = undefined } },
  }
  const dispose = registerPanelApi(webServer, runtime, config)
  assert.equal(route.kind, 'prefix')
  assert.equal(route.path, '/dsh-mu-ssh/v1')
  const server = http.createServer((request, response) => route.handler(request, response))
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${server.address().port}/dsh-mu-ssh/v1`
  const call = async (method, suffix, body) => {
    const response = await fetch(`${base}${suffix}`, {
      method,
      ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    })
    return { status: response.status, doc: await response.json() }
  }
  return {
    call, fake, broker, dispose,
    close: async () => {
      dispose()
      await new Promise(resolve => server.close(resolve))
      await fake.close()
    },
  }
}

test('state shows resources and mounts but never an address or token', async (t) => {
  const env = await setup()
  t.after(env.close)
  const { status, doc } = await env.call('GET', '/state?session=s-a')
  assert.equal(status, 200)
  assert.equal(doc.instance, 'instance-a')
  assert.equal(doc.broker.connected, true)
  assert.equal(doc.resources.length, 2)
  assert.deepEqual(doc.mounts, [])
  const text = JSON.stringify(doc)
  assert.equal(text.includes('10.1.2.3'), false)
  assert.equal(text.includes(env.fake.token), false)
  assert.equal(text.includes('8790'), false)
})

test('mount and unmount go through the panel API', async (t) => {
  const env = await setup()
  t.after(env.close)
  const mounted = await env.call('POST', '/mounts', {
    session: 's-a', resource: 'docker-a', caps: ['ssh:exec', 'ssh:terminal'], approval: true,
  })
  assert.equal(mounted.status, 200)
  assert.deepEqual(mounted.doc.caps, ['ssh:exec', 'ssh:terminal'])
  assert.equal(mounted.doc.approval, true)
  assert.equal(mounted.doc.token, undefined)

  let state = await env.call('GET', '/state?session=s-a')
  assert.equal(typeof state.doc.approvalAvailable, 'boolean')
  assert.equal(state.doc.mounts.length, 1)
  assert.equal(state.doc.mounts[0].own, true)
  assert.equal(state.doc.mounts[0].label, 'dockerA')

  const removed = await env.call('DELETE', `/mounts/${mounted.doc.mount}?session=s-a`)
  assert.equal(removed.status, 200)
  state = await env.call('GET', '/state?session=s-a')
  assert.deepEqual(state.doc.mounts, [])
})

test('an inherited mount is visible to the child and cannot be unmounted there', async (t) => {
  const env = await setup()
  t.after(env.close)
  const mounted = await env.call('POST', '/mounts', { session: 's-parent', resource: 'docker-a' })
  const child = await env.call('GET', '/state?session=s-child')
  assert.equal(child.doc.mounts.length, 1)
  assert.equal(child.doc.mounts[0].own, false)
  assert.equal(child.doc.mounts[0].inherited_from, 's-parent')
  const blocked = await env.call('DELETE', `/mounts/${mounted.doc.mount}?session=s-child`)
  assert.equal(blocked.status, 400)
  assert.equal(blocked.doc.error.code, 'inherited_mount')
  assert.match(blocked.doc.error.hint, /父会话/)
})

test('a pending pairing is surfaced with the user code', async (t) => {
  const env = await setup({ pair: 'pending', token: false })
  t.after(env.close)
  const { doc } = await env.call('GET', '/state?session=s-a')
  assert.equal(doc.broker.connected, false)
  assert.equal(doc.broker.code, 'pairing_pending')
  assert.equal(doc.broker.pairing.user_code, 'ABC234')
  assert.deepEqual(doc.mounts, [])
  const rechecked = await env.call('POST', '/pair', {})
  assert.equal(rechecked.status, 200)
  assert.equal(rechecked.doc.broker.code, 'pairing_pending')
})

test('bad input and unknown routes get actionable JSON errors', async (t) => {
  const env = await setup()
  t.after(env.close)
  const missing = await env.call('POST', '/mounts', { resource: 'docker-a' })
  assert.equal(missing.status, 400)
  assert.equal(missing.doc.error.code, 'missing_session')

  const unknown = await env.call('GET', '/nope')
  assert.equal(unknown.status, 400)
  assert.equal(unknown.doc.error.code, 'not_found')
  assert.match(unknown.doc.error.hint, /state/)

  const bad = await fetch(`${env.fake.url}/unused`).catch(() => null)
  assert.equal(bad === null || bad.status >= 400, true)
})
