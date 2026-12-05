/**
 * Test-only resolution of the host SDK.
 *
 * The plugin imports `@deepseek-ai/dsh-tools` as a peer dependency provided by
 * the running DSH instance; a bare checkout has no such `node_modules`, so the
 * tests symlink the host copy in once.  Nothing here is shipped in the tarball.
 */
import { existsSync, mkdirSync, symlinkSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

function candidates() {
  const list = [process.env.DSH_TOOLS_DIR]
  const home = process.env.HOME ?? ''
  list.push(
    '/usr/local/lib/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai/dsh-tools',
    '/usr/lib/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai/dsh-tools',
    home && path.join(home, '.npm-global/lib/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai/dsh-tools'),
    home && path.join(home, '.dsh/profiles/web/node_modules/@deepseek-ai/dsh-tools'),
  )
  return list.filter(Boolean)
}

export function findHostTools() {
  for (const candidate of candidates()) {
    if (existsSync(path.join(candidate, 'package.json'))) return candidate
  }
  return ''
}

export function ensureHostPackages() {
  const link = path.join(root, 'node_modules', '@deepseek-ai', 'dsh-tools')
  if (existsSync(link)) return true
  const real = findHostTools()
  if (!real) return false
  mkdirSync(path.dirname(link), { recursive: true })
  symlinkSync(real, link, 'dir')
  return true
}

export const REPO_ROOT = path.resolve(root, '..')
