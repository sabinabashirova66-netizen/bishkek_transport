import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'

const web = new URL('../../apps/web/', import.meta.url)
const require = createRequire(new URL('package.json', web))
const { build } = require('esbuild')
const { outputFiles } = await build({
  absWorkingDir: fileURLToPath(web),
  stdin: {
    resolveDir: fileURLToPath(web),
    contents: `
      import React from 'react';
      import { renderToStaticMarkup } from 'react-dom/server';
      import { AnalysisCharts } from './src/components/Analysis';
      import { fixtureSnapshot } from './src/data/analysis-fixture';
      import { fullTripSequences, numeric } from './src/data/analysis';
      export { fixtureSnapshot, fullTripSequences, numeric };
      export function render(snapshot, network) {
        return renderToStaticMarkup(React.createElement(AnalysisCharts, { snapshot, network }));
      }
    `,
  },
  bundle: true,
  format: 'cjs',
  platform: 'node',
  packages: 'external',
  jsx: 'automatic',
  define: { 'import.meta.env.DEV': 'false', 'import.meta.env.VITE_API_URL': 'undefined' },
  write: false,
})
const compiled = { exports: {} }
new Function('require', 'module', 'exports', outputFiles[0].text)(require, compiled, compiled.exports)
const { fixtureSnapshot, fullTripSequences, numeric, render } = compiled.exports
const network = JSON.parse(await readFile(new URL('public/data/map/network.json', web), 'utf8'))
const snapshot = fixtureSnapshot(network)
const stopId = snapshot.estimates[0].stop_id
const rows = snapshot.measurements.filter((row) => row.stop_id === stopId)
const html = render({ ...snapshot, measurements: [...rows, ...snapshot.measurements.filter((row) => row.stop_id !== stopId)
  .map((row) => ({ ...row, arrival_at: '2026-12-05T01:36:00Z' }))] }, network)
assert.match(html, /места закончились; точное число ожидающих неизвестно/)
assert.match(html, /2 подряд/)
assert.match(html, /Загрузка по участкам/)
assert.match(html, /Счётчики дверей/)
assert.match(html, /Время наблюдения не указано/)
assert.match(html, /<strong>0 пасс\.<\/strong> <span>Измерено<\/span>/)
assert.match(html, /<summary><strong>Нет данных<\/strong><\/summary>/)
assert.match(html, /36 … 60 пасс\.\/ч/)
assert.match(html, /<button[^>]+aria-pressed=/)
assert.match(html, /<details><summary>/)
assert.match(render({ ...snapshot, measurements: [], estimates: [] }, network), /В снимке пока нет измерений или оценок/)

const [first, second, unknown] = rows
const capacity = () => 70
assert.equal(fullTripSequences([first, unknown, second], capacity).length, 0)
assert.equal(fullTripSequences([first, first], capacity).length, 0)
assert.equal(fullTripSequences([first, second], () => undefined).length, 1)
assert.equal(numeric({ ...unknown.load_after, value: 0 }), null)
assert.equal(numeric(unknown.boardings), 0)

const css = await readFile(new URL('src/style.css', web), 'utf8')
assert.match(css, /\.analysis-grid\s*\{[^}]+repeat\(2,minmax\(0,1fr\)\)/)
assert.match(css, /@media \(max-width:780px\) \{\s*\.analysis-grid\s*\{ grid-template-columns:minmax\(0,1fr\)/)
console.log('B3 smoke: разметка графиков, нули и пропуски, цензурирование, серии и адаптивные правила проверены.')
