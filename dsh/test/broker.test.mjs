import test from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { appendFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { mkdtemp, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { Broker, readFifoToken, readOneShotFile } from '../src/broker.js'
import { PairingPending } from '../src/errors.js'
import { createFakeBroker } from '../../scripts/broker-fake.mjs'

async function home() {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'dsh-mu-ssh-broker-'))
  await writeFile(path.join(dir, '.keep'), '', 'utf8')
  return dir
}

test('a one-shot token file is read and removed', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'dsh-mu-ssh-token-'))
  const file = path.join(dir, 'broker.token')
  await writeFile(file, '  tok-abc\n', 'utf8')
  assert.equal(await readOneShotFile(file), 'tok-abc')
  assert.equal(existsSync(file), false)
  assert.equal(await readOneShotFile(file), '')
})

test('a FIFO token is read once and the FIFO is unlinked', async (t) => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'dsh-mu-ssh-fifo-'))
  const fifo = path.join(dir, 'broker.fifo')
  try {
    execFileSync('mkfifo', [fifo])
  } catch {
    t.skip('mkfifo is unavailable')
    return
  }
  // A writer that connects after the reader opened the FIFO non-blocking.
  const writing = (async () => {
    await new Promise(resolve => setTimeout(resolve, 80))
    await appendFile(fifo, 'fifo-token-1\n')
  })()
  const token = await readFifoToken(fifo, { timeoutMs: 2000, attempts: 1, gapMs: 50 })
  await writing
  assert.equal(token, 'fifo-token-1')
  assert.equal(existsSync(fifo), false)
})

test('a missing FIFO is not an error and does not block', async () => {
  const token = await readFifoToken('/nonexistent/broker.fifo', { timeoutMs: 10, attempts: 1 })
  assert.equal(token, '')
})

test('the client connects, lists resources and mounts with a session scope', async (t) => {
  const fake = await createFakeBroker()
  t.after(() => fake.close())
  const broker = new Broker({
    instance: 'instance-a', home: await home(),
    env: { DSHMU_BROKER_TOKEN: fake.token }, brokerUrl: fake.url,
  })
  const state = await broker.status()
  assert.equal(state.connected, true)
  assert.equal(state.user, 'alice')
  assert.equal(state.instance, 'instance-a')

  const resources = await broker.resources()
  assert.deepEqual(resources.map(row => row.id).sort(), ['db-prod', 'docker-a'])
  assert.equal(JSON.stringify(resources).includes('10.1.2.3'), false)

  const mount = await broker.mount({ sessionId: 's-1', resource: 'docker-a', caps: ['ssh:exec'], approval: true })
  assert.equal(mount.resource, 'docker-a')
  assert.deepEqual(mount.caps, ['ssh:exec'])
  assert.equal(mount.approval, true)
  assert.ok(mount.token)

  const rows = await broker.mounts('s-1', [])
  assert.equal(rows.length, 1)
  assert.equal(rows[0].mount, mount.mount)
  assert.equal(rows[0].inherited_from, null)

  const other = await broker.mounts('s-2', [])
  assert.deepEqual(other, [])

  const inherited = await broker.mounts('s-child', ['s-1'])
  assert.equal(inherited.length, 1)
  assert.equal(inherited[0].inherited_from, 's-1')

  await broker.unmount(mount.mount)
  assert.deepEqual(await broker.mounts('s-1', []), [])
})

test('the client talks over the api unix socket (no TCP)', async (t) => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'dsh-mu-ssh-sock-'))
  const socketPath = path.join(dir, 'api', 'api.sock')
  const fake = await createFakeBroker({ socketPath })
  t.after(() => fake.close())
  const broker = new Broker({
    instance: 'instance-sock', home: await home(),
    env: { DSHMU_BROKER_TOKEN: fake.token }, socketPath,
    // No brokerUrl: the client must use the socket.
  })
  const state = await broker.status()
  assert.equal(state.connected, true)
  const mount = await broker.mount({ sessionId: 's-sock', resource: 'docker-a', caps: ['ssh:exec'] })
  const rows = await broker.mounts('s-sock', [])
  assert.equal(rows.length, 1)
  assert.equal(rows[0].mount, mount.mount)
  assert.equal(fake.requests.some(request => request.path === '/broker/v1/whoami'), true)
  await broker.unmount(mount.mount)
})

test('a missing api socket is an actionable error', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'dsh-mu-ssh-nosock-'))
  const broker = new Broker({
    instance: 'instance-missing', home: await home(), env: { DSHMU_BROKER_TOKEN: 'x' },
    socketPath: path.join(dir, 'api', 'api.sock'), requestTimeoutMs: 1500,
  })
  await assert.rejects(
    () => broker.resources(),
    error => error.code === 'broker_unreachable'
      && /api socket/.test(error.message)
      && /重启本实例/.test(error.hint),
  )
})

test('a 401 re-pairs once and keeps working', async (t) => {
  const fake = await createFakeBroker({ token: 'the-right-token' })
  t.after(() => fake.close())
  const broker = new Broker({
    instance: 'instance-b', home: await home(),
    env: { DSHMU_BROKER_TOKEN: 'stale-token' }, brokerUrl: fake.url,
  })
  const state = await broker.status()
  assert.equal(state.connected, true)
  assert.ok(fake.requests.some(request => request.path === '/broker/v1/pair'))
})

test('pairing pending is reported with the user code, never a token', async (t) => {
  const fake = await createFakeBroker({ pair: 'pending' })
  t.after(() => fake.close())
  const broker = new Broker({ instance: 'instance-c', home: await home(), env: {}, brokerUrl: fake.url })
  const state = await broker.status()
  assert.equal(state.connected, false)
  assert.equal(state.code, 'pairing_pending')
  assert.equal(state.pairing.user_code, 'ABC234')
  assert.equal(JSON.stringify(state).includes(fake.token), false)
  await assert.rejects(
    () => broker.call('GET', '/broker/v1/resources'),
    error => error instanceof PairingPending && error.code === 'pairing_pending',
  )
  // The panel's next poll notices the human approval and connects.
  fake.approvePair()
  const approved = await broker.status()
  assert.equal(approved.connected, true)
  assert.equal((await broker.resources()).length, 2)
})

test('a denied pairing is reported without a token', async (t) => {
  const fake = await createFakeBroker({ pair: 'pending' })
  t.after(() => fake.close())
  const broker = new Broker({ instance: 'instance-e', home: await home(), env: {}, brokerUrl: fake.url })
  const first = await broker.status()
  assert.equal(first.connected, false)
  assert.equal(first.pairing.user_code, 'ABC234')
  fake.denyPair()
  const denied = await broker.status()
  assert.equal(denied.connected, false)
  assert.equal(denied.code, 'pairing_denied')
  assert.match(denied.hint, /重新检测/)
})

test('an unreachable broker produces an actionable error', async () => {
  const broker = new Broker({
    instance: 'instance-d', home: await home(), env: {}, brokerUrl: 'http://127.0.0.1:1',
    requestTimeoutMs: 1500,
  })
  await assert.rejects(
    () => broker.resources(),
    error => error.code === 'broker_unreachable' && /dsh-muctl/.test(error.hint),
  )
})
