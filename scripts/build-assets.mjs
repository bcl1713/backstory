import { build } from 'esbuild';
import { mkdir, copyFile, readFile, writeFile } from 'node:fs/promises';
import { compile } from 'tailwindcss';
import tokens from '@bcl/design-system/tokens.json' with { type: 'json' };

// Load the shared base without Tailwind Preflight resetting native controls,
// Markdown lists, dialogs and the CodeMirror measurement grid.
const theme = await compile('@import "@bcl/design-system/web/theme.css";', {
  async loadStylesheet(id, base) {
    if (id === 'tailwindcss') return { base, path: id, content: '@tailwind utilities;' };
    const path = import.meta.resolve(id);
    return { base, path, content: await readFile(new URL(path), 'utf8') };
  },
});
// Only exact upstream declarations qualify as generated token lines.
const shared = theme.build([]).split('\n').map(line => {
  // Tailwind emits inline radius aliases back onto :root. A self-reference
  // would invalidate the actual lengths declared by the theme.
  if (/^\s*--(radius-control|radius-card): var\(--\1\);$/.test(line)) return '';
  if (line.trim() === 'font-family: var(--font-sans);') {
    return line + ' /* lint-tokens:allow shared font variable */';
  }
  const match = line.match(/^\s*--([\w-]+): (#[\da-f]+);$/i);
  if (match && Object.values(tokens.themes).some(mode => mode[match[1]] === match[2])) {
    return line + ' /* lint-tokens:allow generated from @bcl/design-system */';
  }
  return line;
}).join('\n');
await build({
  entryPoints: ['static/src/app.css', 'static/src/editor.js', 'static/src/editor-startup.js', 'static/src/shell.js', 'static/src/connectivity.js', 'static/src/wiki-tools.js', 'static/src/math-preview-page.js', 'static/src/diagram-preview-page.js'],
  outdir: 'static',
  bundle: true,
  external: ['/static/math-renderer.js', '/static/graph-controller.js'],
  loader: { '.woff2': 'file' },
  assetNames: 'fonts/[name]-[hash]',
  minify: true,
  logLevel: 'info',
});

await writeFile('static/app.css', shared + '\n' + await readFile('static/app.css', 'utf8'));

// Separate ESM entry: the editor's IIFE import stays a real lazy local load.
await build({ entryPoints: ['static/src/math-renderer.js'], outdir: 'static', bundle: true, format: 'esm', minify: true, logLevel: 'info' });
await build({ entryPoints: ['static/src/graph-physics-worker.js', 'static/src/graph-controller.js', 'static/src/graph.css'], outdir: 'static', bundle: true, format: 'esm', minify: true, logLevel: 'info' });

await mkdir('static/fonts', { recursive: true });
await copyFile('assets/fonts/OFL.txt', 'static/fonts/OFL.txt');
await mkdir('static/licenses', { recursive: true });
// The adapter and core share this MIT license and copyright notice.
await copyFile('node_modules/@replit/codemirror-vim/LICENSE', 'static/licenses/codemirror-vim.txt');
await copyFile('node_modules/@codemirror/autocomplete/LICENSE', 'static/licenses/codemirror-autocomplete.txt');

await copyFile('node_modules/katex/LICENSE', 'static/licenses/katex.txt');
await copyFile('node_modules/@lezer/markdown/LICENSE', 'static/licenses/lezer-markdown.txt');
await copyFile('node_modules/three/LICENSE', 'static/licenses/three.txt');
// Separate public classic bundle; source only crosses the private frame port.
await import('./build-mermaid-frame.mjs');
await import('./build-graphviz-frame.mjs');
await import('./build-vega-lite-frame.mjs');
