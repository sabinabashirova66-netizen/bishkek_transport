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
      import { DecisionOptions } from './src/components/DecisionPanel';
      import { recommendationStatus } from './src/data/decisions';
      export * from './src/data/decisions';
      export * from './src/data/decisions-fixture';
      export * from './src/api/client';
      export function render(items, snapshot, network) {
        return renderToStaticMarkup(React.createElement(DecisionOptions, {
          items, snapshot, network, disabled: false,
          statusOf: item => recommendationStatus(item, snapshot),
          confirm: () => {},
        }));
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
const {
  ApiClient, ApiClientError, createDecisionSubmitter, decisionFailure, decisionHistory, fixtureDecisions,
  fixtureRunId: runId, linkedEvidence, readDecisionJournal, render,
} = compiled.exports
const network = JSON.parse(await readFile(new URL('public/data/map/network.json', web), 'utf8'))
const fixture = fixtureDecisions(network)
const requests = []
let loseResponse = true

// Exercise the production API client against the same contract-shaped responses used in dev.
const api = new ApiClient('https://fixture.example/api/v1', async (url, init) => {
  const parsed = new URL(url)
  const [, resource] = parsed.pathname.split(`/runs/${runId}/`)
  if (resource === 'snapshot') return Response.json(await fixture.snapshot(runId))
  if (resource === 'recommendations') return Response.json(await fixture.recommendations(runId))
  if (resource === 'events') {
    const after = Number(parsed.searchParams.get('after'))
    requests.push({ after })
    return Response.json(await fixture.events(runId, after, 1))
  }
  assert.equal(resource, 'decisions')
  assert.equal(init.method, 'POST')
  assert.equal(init.headers.get('Content-Type'), 'application/json')
  const key = init.headers.get('Idempotency-Key')
  const body = JSON.parse(init.body)
  requests.push({ key, body })
  try {
    const result = await fixture.decide(runId, body, key)
    if (loseResponse) {
      loseResponse = false
      return Promise.reject(new Error('response lost after commit'))
    }
    return Response.json(result, { status: 201 })
  } catch (error) {
    return Response.json({ code: error.code, message: error.message }, { status: error.status })
  }
})

const [{ items }, snapshot] = await Promise.all([api.recommendations(runId), api.snapshot(runId)])
const [hold, reserve, shortTurn, frequency] = items
const html = render(items, snapshot, network)
const [intervalProblem, capacityProblem] = html.split('</section>')
assert.match(intervalProblem, /Сбой интервала/)
assert.match(intervalProblem, /14 мин/)
assert.match(intervalProblem, /Интервал после удержания/)
assert.match(intervalProblem, /Задержка пассажиров в салоне/)
assert.match(intervalProblem, /Число мест остаётся прежним/)
assert.match(intervalProblem, /Границы · 8 … 10 мин/)
assert.doesNotMatch(capacityProblem, /Задержать автобус на остановке/)
assert.match(capacityProblem, /Дефицит вместимости/)
assert.match(capacityProblem, /70 пасс\./)
assert.match(capacityProblem, /точное число ожидающих неизвестно/)
assert.match(capacityProblem, /Нет готовой резервной машины/)
assert.match(capacityProblem, /Точка разворота не подтверждена/)
for (const article of capacityProblem.split('</article>').slice(0, 2)) {
  assert.match(article, /disabled="">Принять/)
  assert.match(article, /disabled="">Отклонить/)
}
assert.equal(linkedEvidence(['b4-interval', 'absent'], snapshot).unresolved[0], 'absent')

const missingLoad = { ...snapshot.measurements[0], load_after: { ...snapshot.measurements[0].load_after, status: 'unavailable', value: null } }
const sensorHtml = render([], {
  ...snapshot,
  measurements: [missingLoad],
  vehicles: [],
  alerts: [{
    id: 'sensor-quality', kind: 'DATA_QUALITY', severity: 'warning',
    message: 'Счётчик дверей не передал измерение.', evidence_ids: [missingLoad.trip_id],
  }],
}, network)
assert.match(sensorHtml, /Недостаточно данных/)
assert.match(sensorHtml, /Загрузка после остановки<\/dt><dd>Нет данных/)
assert.doesNotMatch(sensorHtml, /Принять|0 пасс\./)

const decide = createDecisionSubmitter(api)
assert.equal(decide(runId, reserve, 'accept', snapshot), undefined)
assert.equal(decide(runId, shortTurn, 'reject', snapshot), undefined)
assert.equal(decide(runId, hold, 'accept', { ...snapshot, simulation_time: hold.expires_at }), undefined)
assert.equal(decide('other-run', hold, 'accept', snapshot), undefined)
assert.equal(requests.length, 0)
assert.match(render([hold], { ...snapshot, simulation_time: hold.expires_at }, network), /Срок рекомендации истёк/)

const pending = decide(runId, hold, 'accept', snapshot)
assert.equal(decide(runId, hold, 'accept', snapshot), undefined)
await assert.rejects(pending, (error) => error.status === 0 && !decisionFailure(error).refresh)
const accepted = await createDecisionSubmitter(api)(runId, hold, 'accept', snapshot)
assert.equal(accepted.choice, 'accept')
assert.equal(accepted.execution_status, 'pending')
assert.equal(requests[0].key, requests[1].key)
assert.deepEqual(requests[0].body, { recommendation_id: hold.id, choice: 'accept', actor: 'dispatcher' })
assert.deepEqual(requests[0].body, requests[1].body)

await assert.rejects(decide(runId, hold, 'reject', snapshot), (error) => {
  assert.equal(error.status, 409)
  assert.equal(decisionFailure(error).refresh, true)
  assert.match(decisionFailure(error).message, /Сервер не подтвердил решение/)
  return true
})
const expired = decisionFailure(new ApiClientError('Expired', 409, 'RECOMMENDATION_EXPIRED'))
assert.match(expired.message, /Срок рекомендации истёк/)
assert.equal(expired.kind, 'expired')
assert.equal(expired.refresh, true)

const rejected = await decide(runId, frequency, 'reject', snapshot)
assert.equal(rejected.choice, 'reject')
assert.equal(rejected.execution_status, 'not_applicable')
assert.notEqual(requests[0].key, requests[3].key)
assert.equal((await api.recommendations(runId)).items[0].status, 'decided')
const events = await readDecisionJournal(api, runId)
assert.deepEqual(requests.slice(-2), [{ after: 0 }, { after: 1 }])
assert.equal(events.length, 2)
const applied = { ...events[0], sequence: 3, kind: 'execution', payload: { decision_id: accepted.id, execution_status: 'applied' } }
const history = decisionHistory([applied, ...events], [accepted])
assert.equal(history.length, 2)
assert.equal(history.find((item) => item.id === accepted.id).execution_status, 'applied')
assert.equal(history.find((item) => item.id === rejected.id).execution_status, 'not_applicable')
console.log('B4 smoke: проблемы, доказательства, запреты, принятие, отклонение, повтор, конфликт, срок и журнал.')
