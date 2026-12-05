#!/usr/bin/env node
/**
 * Build the plugin bundle the extension ships in `bundles/`.
 *
 *   1. rebuild the browser half (esbuild; devDependency, never shipped);
 *   2. `npm pack` the plugin (offline, no install scripts, zero runtime deps);
 *   3. verify the tarball has the real package name/version, `lib/client.js`
 *      and `cordis.patch.yml`, then copy it to
 *      `bundles/dsh-client-<extension>-<plugin-ver>.tgz` (docs/35).
 *
 * The platform imports that tarball as an approved `source=apk` asset and marks
 * it `managed_by: ssh`, so the package is shown as 随扩展 and cannot be updated
 * or removed from the plugin page — upgrading means replacing the apk.
 */
import { execFileSync } from 'node:child_process'
import { copyFileSync, cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const pluginDir = path.join(root, 'dsh')
const pkg = JSON.parse(readFileSync(path.join(pluginDir, 'package.json'), 'utf8'))
const manifest = JSON.parse(readFileSync(path.join(root, 'manifest.json'), 'utf8'))
const bundleName = `dsh-client-${manifest.name}-${pkg.version}.tgz`
const require = createRequire(import.meta.url)

if (!existsSync(path.join(pluginDir, 'node_modules', 'esbuild'))) {
  console.error('pack-plugin: run `npm install` in dsh/ first (esbuild is needed to build lib/client.js)')
  process.exit(1)
}
console.log('pack-plugin: building the client bundle')
execFileSync(process.execPath, ['build.mjs'], { cwd: pluginDir, stdio: 'inherit' })

console.log('pack-plugin: npm pack')
const cache = mkdtempSync(path.join(os.tmpdir(), 'dsh-mu-ssh-npm-cache-'))
const output = execFileSync('npm', ['pack', '--silent', '--ignore-scripts', '--cache', cache], {
  cwd: pluginDir, encoding: 'utf8',
}).trim().split('\n').filter(Boolean)
const tarball = path.join(pluginDir, output[output.length - 1])
if (!existsSync(tarball)) {
  console.error(`pack-plugin: npm pack produced no tarball (${output.join(', ')})`)
  process.exit(1)
}

// Verify what the platform will read before we publish it.
const entries = execFileSync('tar', ['tzf', tarball], { encoding: 'utf8' }).split('\n').filter(Boolean)
for (const required of ['package/package.json', 'package/cordis.patch.yml', 'package/lib/client.js']) {
  if (!entries.includes(required)) {
    console.error(`pack-plugin: ${required} is missing from the tarball`)
    process.exit(1)
  }
}
const packed = JSON.parse(execFileSync('tar', ['xzf', tarball, '-O', 'package/package.json'], { encoding: 'utf8' }))
if (packed.name !== pkg.name || packed.version !== pkg.version) {
  console.error(`pack-plugin: tarball says ${packed.name}@${packed.version}, expected ${pkg.name}@${pkg.version}`)
  process.exit(1)
}

const targetDir = path.join(root, 'bundles')
mkdirSync(targetDir, { recursive: true })
// Only the current version may ship: an older tarball next to it would be
// imported as a second asset (and the platform would keep the stale policy).
for (const entry of readdirSync(targetDir)) {
  if (entry.endsWith('.tgz') && entry !== bundleName) {
    console.log(`pack-plugin: removing stale bundle ${entry}`)
    rmSync(path.join(targetDir, entry), { force: true })
  }
}
const target = path.join(targetDir, bundleName)
rmSync(target, { force: true })
copyFileSync(tarball, target)
rmSync(tarball, { force: true })

// New platform contract: ship the unpacked plugin under `plugin/` (manifest
// plugin.dir).  It is installed directly into instance profiles and
// /opt/dsh-mu-plugins; keep the tarball too for older 0.9x platforms that still
// import `bundles/*.tgz` (same package/version, so the two mechanisms agree).
console.log('pack-plugin: unpacking plugin/ for plugin.dir')
const unpack = mkdtempSync(path.join(os.tmpdir(), 'dsh-mu-ssh-plugin-'))
try {
  execFileSync('tar', ['xzf', target, '-C', unpack])
  const pluginOut = path.join(root, 'plugin')
  rmSync(pluginOut, { recursive: true, force: true })
  mkdirSync(pluginOut, { recursive: true })
  cpSync(path.join(unpack, 'package'), pluginOut, { recursive: true })
  const shipped = JSON.parse(readFileSync(path.join(pluginOut, 'package.json'), 'utf8'))
  if (shipped.name !== pkg.name || shipped.version !== pkg.version) {
    console.error('pack-plugin: plugin/package.json mismatch')
    process.exit(1)
  }
} finally {
  rmSync(unpack, { recursive: true, force: true })
}

const kb = Math.round(statSync(target).size / 1024)
console.log(`pack-plugin: wrote ${path.relative(root, target)} (${kb} KB, ${entries.length} files)`)
console.log(`pack-plugin: wrote plugin/ (${pkg.name}@${pkg.version})`)
console.log(`pack-plugin: next: sh pack-apk.sh`)
