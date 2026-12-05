import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, readFile, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { Broker } from '../src/broker.js'
import { GATE_MESSAGE } from '../src/protocol.js'
import { fakeAgent, fakeContext, fakeExec, parseJson, toolNames } from './harness.mjs'
import { ensureHostPackages } from './host.mjs'
import { createFakeBroker } from '../../scripts/broker-fake.mjs'

const hosted = ensureHostPackages()
const skip = hosted ? false : 'host @deepseek-ai/dsh-tools is not installed'
const { registerTools } = hosted ? await import('../src/tools.js') : {}

async function setup() {
  const fake = await createFakeBroker()
  const home = await mkdtemp(path.join(os.tmpdir(), 'dsh-mu-ssh-tools-'))
  const broker = new Broker({
    instance: 'instance-a', home, env: { DSHMU_BROKER_TOKEN: fake.token }, brokerUrl: fake.url,
  })
  const agents = new Map([
    ['s-a', fakeAgent('s-a')],
    ['s-b', fakeAgent('s-b')],
    ['s-parent', fakeAgent('s-parent')],
    ['s-child', fakeAgent('s-child', { parentSession: 's-parent', cwd: home })],
  ])
  const { ctx, tools, hooks } = fakeContext({ agents })
  const config = { instance: 'instance-a', apiPrefix: '/dsh-mu-ssh/v1', home }
  const runtime = { ctx, broker, config, logger: ctx.logger }
  const dispose = registerTools(ctx, runtime)
  return {
    fake, broker, home, agents, ctx, tools, hooks, runtime, dispose,
    close: async () => { dispose(); await fake.close() },
    approvalHook: () => hooks.find(item => item.event === 'tools/pre-execute')?.listener,
  }
}

test('registers exactly the five ssh_* tools with validated schemas', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  assert.deepEqual(toolNames(env.tools), ['mu_ssh_download', 'mu_ssh_exec', 'mu_ssh_list', 'mu_ssh_terminal', 'mu_ssh_upload'])
  const exec = env.tools.get('mu_ssh_exec')
  assert.equal(exec.name, 'mu_ssh_exec')
  assert.equal(exec.parameters.type, 'object')
  assert.deepEqual(exec.parameters.required, ['command'])
  assert.equal(exec.parameters.properties.command.type, 'string')
  assert.equal(exec.parameters.properties.timeoutMs.type, 'integer')
  assert.deepEqual(exec.output.schema, { type: 'string' })
  assert.deepEqual(exec.output.render([], 'hi'), [{ type: 'text', text: 'hi' }])
  const terminal = env.tools.get('mu_ssh_terminal')
  assert.deepEqual(terminal.parameters.properties.action.enum, ['open', 'write', 'read', 'close'])
  for (const name of ['mu_ssh_list', 'mu_ssh_exec', 'mu_ssh_terminal', 'mu_ssh_upload', 'mu_ssh_download']) {
    const properties = Object.keys(env.tools.get(name).parameters.properties ?? {})
    assert.equal(properties.some(key => /host|address|password|token|key/i.test(key)), false,
      `${name} must not expose addressing or credential parameters`)
  }
})

test('mu_ssh_list explains the empty state instead of failing', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  const tool = env.tools.get('mu_ssh_list')
  const result = parseJson(await tool.execute({}, fakeExec(env.agents.get('s-a'))))
  assert.deepEqual(result.mounts, [])
  assert.equal(result.note, GATE_MESSAGE)
  assert.match(result.hint, /「远端」面板/)
})

test('mu_ssh_exec without a mount fails with the gate copy', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  const tool = env.tools.get('mu_ssh_exec')
  await assert.rejects(
    () => tool.execute({ command: 'ls' }, fakeExec(env.agents.get('s-a'), { command: 'ls' })),
    error => error.message === GATE_MESSAGE && /挂载/.test(error.hint),
  )
})

test('mu_ssh_exec runs through the mount and leaks no address', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  await env.broker.mount({ sessionId: 's-a', resource: 'docker-a', caps: ['ssh:exec'] })
  const tool = env.tools.get('mu_ssh_exec')
  const result = parseJson(await tool.execute({ command: 'ls -la' },
    fakeExec(env.agents.get('s-a'), { command: 'ls -la' })))
  assert.equal(result.exit, 0)
  assert.match(result.stdout, /ran: ls -la/)
  assert.equal(result.resource, 'docker-a')
  assert.equal(JSON.stringify(result).includes('10.1.2.3'), false)
  assert.equal(JSON.stringify(result).includes(env.fake.token), false)
})

test('multiple mounts require an explicit resource', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  await env.broker.mount({ sessionId: 's-a', resource: 'docker-a' })
  await env.broker.mount({ sessionId: 's-a', resource: 'db-prod' })
  const tool = env.tools.get('mu_ssh_exec')
  await assert.rejects(
    () => tool.execute({ command: 'true' }, fakeExec(env.agents.get('s-a'), { command: 'true' })),
    error => error.code === 'mount_ambiguous' && /docker-a/.test(error.message) && /db-prod/.test(error.message),
  )
  const before = env.fake.requests.length
  const result = parseJson(await tool.execute({ resource: 'db-prod', command: 'uptime' },
    fakeExec(env.agents.get('s-a'), { resource: 'db-prod', command: 'uptime' })))
  assert.equal(result.resource, 'db-prod')
  const execRequest = env.fake.requests.slice(before).find(row => row.path.endsWith('/ssh/exec'))
  assert.match(execRequest.path, /m-fake2\//)
})

test('a mount without ssh:terminal cannot open a terminal', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  await env.broker.mount({ sessionId: 's-a', resource: 'db-prod', caps: ['ssh:exec'] })
  const tool = env.tools.get('mu_ssh_terminal')
  await assert.rejects(
    () => tool.execute({ action: 'open' }, fakeExec(env.agents.get('s-a'), { action: 'open' }, { name: 'mu_ssh_terminal' })),
    error => error.code === 'capability_missing' && /ssh:terminal/.test(error.message),
  )
})

test('approval mounts ask a human before every gated call', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  const approval = await env.broker.mount({ sessionId: 's-a', resource: 'docker-a', approval: true })
  await env.broker.mount({ sessionId: 's-b', resource: 'docker-a', approval: false })
  const hook = env.approvalHook()
  assert.equal(typeof hook, 'function')

  const exec = fakeExec(env.agents.get('s-a'), { command: 'whoami' })
  let next = 0
  const decision = await hook(exec, async () => { next += 1; return { kind: 'allow' } })
  assert.equal(decision.kind, 'ask')
  assert.match(decision.displayReason.zh, /dockerA/)
  assert.equal(next, 0)

  // danger-full-access already granted the agent full access; the host will
  // not ask, so the extension must not turn this into a denial.
  const oldMode = process.env.DSH_PERMISSION_MODE
  process.env.DSH_PERMISSION_MODE = 'danger-full-access'
  try {
    assert.deepEqual(await hook(exec, async () => ({ kind: 'allow' })), { kind: 'allow' })
  } finally {
    if (oldMode === undefined) delete process.env.DSH_PERMISSION_MODE
    else process.env.DSH_PERMISSION_MODE = oldMode
  }

  const tool = env.tools.get('mu_ssh_exec')
  const before = env.fake.requests.length
  await tool.execute({ command: 'whoami' }, exec)
  const body = env.fake.requests.slice(before).find(row => row.path.endsWith('/ssh/exec')).body
  assert.equal(body.approved, true)
  assert.equal(body.session, 's-a')

  // A terminal asks to open and per submitted command, but reading output and
  // closing are not new decisions.
  const terminalAsk = fakeExec(env.agents.get('s-a'), { action: 'open' }, { name: 'mu_ssh_terminal' })
  assert.equal((await hook(terminalAsk, async () => ({ kind: 'allow' }))).kind, 'ask')
  const terminalRead = fakeExec(env.agents.get('s-a'), { action: 'read' }, { name: 'mu_ssh_terminal' })
  assert.deepEqual(await hook(terminalRead, async () => ({ kind: 'allow' })), { kind: 'allow' })
  const terminalWrite = fakeExec(env.agents.get('s-a'), { action: 'write' }, { name: 'mu_ssh_terminal' })
  assert.equal((await hook(terminalWrite, async () => ({ kind: 'allow' }))).kind, 'ask')

  // A non-approval mount and an unrelated tool never ask.
  const relaxed = fakeExec(env.agents.get('s-b'), { command: 'whoami' })
  assert.deepEqual(await hook(relaxed, async () => ({ kind: 'allow' })), { kind: 'allow' })
  assert.deepEqual(await hook(fakeExec(env.agents.get('s-a'), {}, { name: 'bash' }),
    async () => ({ kind: 'allow' })), { kind: 'allow' })
  assert.equal(approval.approval, true)
})

test('mounts are isolated per session and inherited from a parent', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  const mount = await env.broker.mount({ sessionId: 's-parent', resource: 'docker-a' })
  const tool = env.tools.get('mu_ssh_exec')

  await assert.rejects(
    () => tool.execute({ command: 'true' }, fakeExec(env.agents.get('s-a'), { command: 'true' })),
    error => error.message === GATE_MESSAGE,
  )

  const child = parseJson(await tool.execute({ command: 'true' },
    fakeExec(env.agents.get('s-child'), { command: 'true' })))
  assert.equal(child.resource, 'docker-a')

  const listed = parseJson(await env.tools.get('mu_ssh_list').execute({},
    fakeExec(env.agents.get('s-child'))))
  assert.equal(listed.mounts.length, 1)
  assert.equal(listed.mounts[0].inherited, true)
  assert.equal(listed.mounts[0].inherited_from, 's-parent')

  await env.broker.unmount(mount.mount)
  await assert.rejects(
    () => tool.execute({ command: 'true' }, fakeExec(env.agents.get('s-child'), { command: 'true' })),
    error => error.message === GATE_MESSAGE,
  )
})

test('interactive terminal opens, writes, reads and closes through the mount', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  await env.broker.mount({ sessionId: 's-a', resource: 'docker-a' })
  const tool = env.tools.get('mu_ssh_terminal')
  const agent = env.agents.get('s-a')
  const opened = parseJson(await tool.execute({ action: 'open' },
    fakeExec(agent, { action: 'open' }, { name: 'mu_ssh_terminal' })))
  assert.ok(opened.terminal)
  assert.equal(opened.alive, true)

  const written = parseJson(await tool.execute({ action: 'write', terminal: opened.terminal, text: 'echo hi\n' },
    fakeExec(agent, { action: 'write', terminal: opened.terminal, text: 'echo hi\n' }, { name: 'mu_ssh_terminal' })))
  assert.equal(written.alive, true)

  const read = parseJson(await tool.execute({ action: 'read', terminal: opened.terminal, waitMs: 10 },
    fakeExec(agent, { action: 'read', terminal: opened.terminal, waitMs: 10 }, { name: 'mu_ssh_terminal' })))
  assert.match(read.output, /line: echo hi/)

  const closed = parseJson(await tool.execute({ action: 'close', terminal: opened.terminal },
    fakeExec(agent, { action: 'close', terminal: opened.terminal }, { name: 'mu_ssh_terminal' })))
  assert.equal(closed.alive, false)

  await assert.rejects(
    () => tool.execute({ action: 'read', terminal: opened.terminal },
      fakeExec(agent, { action: 'read', terminal: opened.terminal }, { name: 'mu_ssh_terminal' })),
    error => error.code === 'unknown_terminal',
  )
})

test('upload and download round-trip files without an SSH client', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  await env.broker.mount({ sessionId: 's-a', resource: 'docker-a' })
  const agent = env.agents.get('s-a')
  const local = path.join(env.home, 'report.txt')
  await writeFile(local, 'hello from the instance\n', 'utf8')

  const uploaded = parseJson(await env.tools.get('mu_ssh_upload').execute(
    { localPath: local, remotePath: '/tmp/report.txt' },
    fakeExec(agent, { localPath: local, remotePath: '/tmp/report.txt' }, { name: 'mu_ssh_upload' }),
  ))
  assert.equal(uploaded.bytes, 'hello from the instance\n'.length)
  assert.equal(uploaded.resource, 'docker-a')

  const target = path.join(env.home, 'copy.txt')
  const downloaded = parseJson(await env.tools.get('mu_ssh_download').execute(
    { remotePath: '/tmp/report.txt', localPath: target },
    fakeExec(agent, { remotePath: '/tmp/report.txt', localPath: target }, { name: 'mu_ssh_download' }),
  ))
  assert.equal(downloaded.bytes, uploaded.bytes)
  assert.equal(await readFile(target, 'utf8'), 'hello from the instance\n')

  await assert.rejects(
    () => env.tools.get('mu_ssh_download').execute(
      { remotePath: '/tmp/report.txt', localPath: target },
      fakeExec(agent, { remotePath: '/tmp/report.txt', localPath: target }, { name: 'mu_ssh_download' }),
    ),
    error => error.code === 'file_exists' && /overwrite/.test(error.hint),
  )
  const replaced = parseJson(await env.tools.get('mu_ssh_download').execute(
    { remotePath: '/tmp/report.txt', localPath: target, overwrite: true },
    fakeExec(agent, { remotePath: '/tmp/report.txt', localPath: target, overwrite: true }, { name: 'mu_ssh_download' }),
  ))
  assert.equal(replaced.bytes, uploaded.bytes)
})

test('upload reports a missing local file with a next step', { skip }, async (t) => {
  const env = await setup()
  t.after(env.close)
  await env.broker.mount({ sessionId: 's-a', resource: 'docker-a' })
  await assert.rejects(
    () => env.tools.get('mu_ssh_upload').execute(
      { localPath: '/nonexistent/file.bin', remotePath: '/tmp/x' },
      fakeExec(env.agents.get('s-a'), { localPath: '/nonexistent/file.bin', remotePath: '/tmp/x' }, { name: 'mu_ssh_upload' }),
    ),
    error => error.code === 'local_read_failed' && /绝对路径/.test(error.hint),
  )
})
