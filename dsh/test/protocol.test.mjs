import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdir, mkdtemp, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { readFileSync } from 'node:fs'
import * as protocol from '../src/protocol.js'
import { normalizePrefix, resolveConfig } from '../src/config.js'
import { resolveBrokerUrl, validateBrokerUrl } from '../src/broker.js'

const pkg = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))

test('package and protocol versions agree', () => {
  assert.equal(protocol.PLUGIN_VERSION, pkg.version)
  assert.equal(protocol.PLUGIN_ID, pkg.name)
  assert.equal(pkg.dsh.ext, 'ssh')
  assert.equal(pkg.dsh.bundle.patch, './cordis.patch.yml')
  assert.equal(pkg.dsh.client.platform, 'web')
})

test('production transport is the extension api unix socket', () => {
  assert.equal(protocol.EXTENSION_NAME, 'ssh')
  assert.equal(protocol.API_SOCKET, '/run/dsh-mu-ext/ssh/api.sock')
  assert.equal(protocol.HOST_API_SOCKET, '/run/dsh-mu/ext/ssh/api/api.sock')
  assert.equal(Object.hasOwn(protocol, 'BROKER_PORT'), false)
  assert.equal(Object.hasOwn(protocol, 'DEFAULT_BROKER_URL'), false)
})

test('the model-facing tool set is exactly the required five', () => {
  assert.deepEqual(Object.values(protocol.TOOL_NAMES).sort(),
    ['mu_ssh_download', 'mu_ssh_exec', 'mu_ssh_list', 'mu_ssh_terminal', 'mu_ssh_upload'])
})

test('capabilities match the cross-end spec', () => {
  assert.deepEqual(protocol.CAPABILITIES, ['ssh:exec', 'ssh:terminal', 'ssh:transfer'])
  for (const cap of protocol.CAPABILITIES) {
    assert.ok(protocol.CAP_LABELS[cap], `missing label for ${cap}`)
  }
})

test('the gate copy is the requirement wording', () => {
  assert.equal(protocol.GATE_MESSAGE,
    '当前会话没有挂载任何 SSH 资源，请让用户在「远端」面板挂载后再试。')
  assert.match(protocol.GATE_HINT, /「远端」面板/)
})

test('static broker routes are the contract values', () => {
  assert.equal(protocol.ROUTES.health, '/health')
  assert.equal(protocol.ROUTES.pair, '/broker/v1/pair')
  assert.equal(protocol.ROUTES.whoami, '/broker/v1/whoami')
  assert.equal(protocol.ROUTES.resources, '/broker/v1/resources')
  assert.equal(protocol.ROUTES.mounts, '/broker/v1/mounts')
  assert.equal(protocol.MOUNT_ROUTES.exec('m-1'), '/broker/v1/mounts/m-1/ssh/exec')
  assert.equal(protocol.MOUNT_ROUTES.terminal('m-1'), '/broker/v1/mounts/m-1/ssh/terminal')
  assert.equal(protocol.MOUNT_ROUTES.upload('m-1'), '/broker/v1/mounts/m-1/ssh/upload')
  assert.equal(protocol.MOUNT_ROUTES.download('m-1'), '/broker/v1/mounts/m-1/ssh/download')
  assert.equal(protocol.MOUNT_ROUTES.tunnel('m-1'), '/broker/v1/mounts/m-1/tunnel')
})

test('the plugin may only dial a loopback broker', () => {
  assert.equal(validateBrokerUrl('http://127.0.0.1:8790'), 'http://127.0.0.1:8790')
  assert.equal(validateBrokerUrl('http://localhost:8790/'), 'http://localhost:8790')
  assert.equal(validateBrokerUrl('http://[::1]:8790'), 'http://[::1]:8790')
  assert.throws(() => validateBrokerUrl('http://10.1.2.3:8790'), /loopback/)
  assert.throws(() => validateBrokerUrl('https://127.0.0.1:8790'), /loopback/)
  assert.throws(() => validateBrokerUrl('not a url'), /合法/)
})

test('broker discovery: no override means the unix socket', async () => {
  const home = await mkdtemp(path.join(os.tmpdir(), 'dsh-mu-ssh-home-'))
  await mkdir(path.join(home, '.dsh-mu'), { recursive: true })
  // Production: no TCP override at all -> the client uses the api socket.
  assert.equal(resolveBrokerUrl({ home, env: {} }), '')
  await writeFile(path.join(home, '.dsh-mu', 'broker.url'), 'http://127.0.0.1:9000\n', 'utf8')
  assert.equal(resolveBrokerUrl({ home, env: {} }), 'http://127.0.0.1:9000')
  assert.equal(resolveBrokerUrl({ home, env: { DSHMU_BROKER_URL: 'http://127.0.0.1:9001' } }),
    'http://127.0.0.1:9001')
  assert.equal(resolveBrokerUrl({
    home, brokerUrl: 'http://127.0.0.1:9002', env: { DSHMU_BROKER_URL: 'http://127.0.0.1:9001' },
  }), 'http://127.0.0.1:9002')
  await writeFile(path.join(home, '.dsh-mu', 'broker.url'), 'http://example.com:9000\n', 'utf8')
  assert.throws(() => resolveBrokerUrl({ home, env: {} }), /loopback/)
})

test('config resolution normalizes the api prefix and instance name', () => {
  assert.equal(normalizePrefix(''), protocol.API_PREFIX)
  assert.equal(normalizePrefix('dsh-mu-ssh/v1/'), '/dsh-mu-ssh/v1')
  const config = resolveConfig({ apiPrefix: 'custom/v1/', instance: 'inst-1', brokerUrl: 'http://127.0.0.1:1' })
  assert.equal(config.apiPrefix, '/custom/v1')
  assert.equal(config.instance, 'inst-1')
  assert.equal(config.brokerUrl, 'http://127.0.0.1:1')
  assert.equal(config.socketPath, '')
  assert.ok(config.home.endsWith('.dsh'))
  assert.equal(resolveConfig(undefined).instance.length > 0, true)
})
