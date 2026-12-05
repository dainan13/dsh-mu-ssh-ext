/**
 * Build the browser half of the plugin.
 *
 * The instance installs the published tarball offline (`file:`), so
 * `lib/client.js` is committed and shipped — this script only regenerates it.
 * The host's client module loader executes the bundle as a classic script that
 * registers a factory (`window.__ModuleLoader__.load`), and `react`,
 * `react-dom` and the UI primitives come from the platform seed table.
 *
 *   npm install      # devDependencies: esbuild, react, react-dom (never shipped)
 *   npm run build
 */
import { build } from 'esbuild'
import { readFileSync } from 'node:fs'

const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8'))
const pluginId = pkg.name

await build({
  entryPoints: ['src/client.jsx'],
  outfile: 'lib/client.js',
  bundle: true,
  format: 'cjs',
  platform: 'browser',
  target: 'es2022',
  jsx: 'automatic',
  minify: true,
  treeShaking: true,
  legalComments: 'none',
  sourcemap: false,
  external: [
    'react',
    'react/jsx-runtime',
    'react-dom',
    '@deepseek-ai/dsh-client-ui-primitives',
  ],
  loader: { '.css': 'text' },
  banner: {
    js: `window.__ModuleLoader__.load({ id: ${JSON.stringify(pluginId)}, factory: (require) => { var module = { exports: {} }; var exports = module.exports;`,
  },
  footer: { js: 'return module.exports; } });' },
  logLevel: 'info',
})
