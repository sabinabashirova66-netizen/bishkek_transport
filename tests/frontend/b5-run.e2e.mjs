import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { createRequire } from 'node:module'
import { setTimeout as delay } from 'node:timers/promises'

const api = new URL(process.env.B5_API_URL ?? 'http://127.0.0.1:8000')
const dist = new URL('../../apps/web/dist/', import.meta.url)
const require = createRequire(new URL('../../apps/web/package.json', import.meta.url))
const seed = Number(process.env.B5_SEED ?? 42)
const scenarioId = process.env.B5_SCENARIO_ID
const policies = ['FIXED', 'HEADWAY', 'CAPACITY_AWARE']

async function apiJson(path) {
  const response = await fetch(new URL('/api/v1' + path, api), { signal: AbortSignal.timeout(5000) })
  assert.ok(response.ok, `${path}: HTTP ${response.status}`)
  return response.json()
}

async function until(description, predicate, timeout = 15000) {
  const deadline = Date.now() + timeout
  do {
    const result = await predicate()
    if (result) return result
    await delay(200)
  } while (Date.now() < deadline)
  assert.fail(description)
}

// The proxy serves the built application and forwards the real A5 API.
// Cut just SSE so snapshot and journal polling remain available.
const streams = new Set()
const upstreamStreams = new Set()
const resumed = []
const delivered = new Set()
const pollRequests = []
let cut = false
const mime = { js: 'text/javascript', css: 'text/css', html: 'text/html', geojson: 'application/geo+json' }
const proxy = createServer(async (req, res) => {
  const path = new URL(req.url, 'http://localhost').pathname
  try {
    if (!path.startsWith('/api/v1/')) {
      const asset = new URL('.' + (path === '/' ? '/index.html' : path), dist)
      if (!asset.href.startsWith(dist.href)) { res.writeHead(404).end(); return }
      res.writeHead(200, { 'Content-Type': mime[path === '/' ? 'html' : path.split('.').at(-1)] ?? 'application/octet-stream' })
      res.end(await readFile(asset))
      return
    }

    const stream = path.endsWith('/stream')
    if (stream && req.headers['last-event-id']) resumed.push(req.headers['last-event-id'])
    if (cut && stream) { res.writeHead(200, { 'Content-Type': 'text/event-stream' }); res.end(); return }
    if (cut && path.endsWith('/snapshot')) pollRequests.push(path)
    const controller = new AbortController()
    res.on('close', () => controller.abort())
    const incoming = {
      ...(req.headers['content-type'] ? { 'Content-Type': req.headers['content-type'] } : {}),
      ...(req.headers['idempotency-key'] ? { 'Idempotency-Key': req.headers['idempotency-key'] } : {}),
      ...(req.headers['last-event-id'] ? { 'Last-Event-ID': req.headers['last-event-id'] } : {}),
    }
    const upstream = await fetch(new URL(req.url, api), {
      method: req.method, headers: incoming, signal: controller.signal,
      ...(req.method === 'POST' && { body: req, duplex: 'half' }),
    })
    res.writeHead(upstream.status, { 'Content-Type': upstream.headers.get('content-type') ?? 'application/json' })
    res.flushHeaders()
    if (stream) { streams.add(res); upstreamStreams.add(controller) }
    try {
      const decoder = new TextDecoder()
      let tail = ''
      if (upstream.body) for await (const chunk of upstream.body) {
        res.write(chunk)
        if (!stream) continue
        const lines = (tail + decoder.decode(chunk, { stream: true })).split('\n')
        tail = lines.pop()
        for (const line of lines) {
          const id = /^id:\s*(\d+)\s*$/.exec(line)?.[1]
          if (id) delivered.add(id)
        }
      }
      res.end()
    } finally {
      streams.delete(res)
      upstreamStreams.delete(controller)
    }
  } catch {
    if (!res.headersSent) res.writeHead(502)
    res.end()
  }
})

function waitResponse(page, path, method) {
  return page.waitForResponse((response) => new URL(response.url()).pathname.endsWith(path) && response.request().method() === method)
}

async function clickResponse(page, name, path, method = 'POST') {
  const [response] = await Promise.all([waitResponse(page, path, method), page.getByRole('button', { name, exact: true }).click()])
  assert.ok(response.ok(), `${name}: HTTP ${response.status()}: ${await response.text()}`)
  return response.json()
}

await readFile(new URL('index.html', dist))
assert.ok(scenarioId, 'Укажите B5_SCENARIO_ID сценария A5 с посадками, высадками и исполнимой рекомендацией.')
assert.ok(Number.isSafeInteger(seed))
await apiJson('/health')
const catalog = await apiJson('/scenarios')
assert.ok(catalog.items.some((item) => item.id === scenarioId), `Сценарий ${scenarioId} отсутствует в каталоге.`)
const { chromium } = require('playwright')
proxy.listen(0, '127.0.0.1')
await once(proxy, 'listening')
let browser
try {
  browser = await chromium.launch({
    executablePath: process.env.B5_CHROMIUM || undefined,
    args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
  })
  const page = await browser.newPage()
  page.setDefaultTimeout(15000)
  await page.goto(`http://127.0.0.1:${proxy.address().port}/`)
  await page.getByLabel('Сценарий', { exact: true }).selectOption(scenarioId)
  await page.getByLabel('Seed', { exact: true }).fill(String(seed))

  async function create(policy) {
    await page.getByLabel('Политика', { exact: true }).selectOption(policy)
    const run = await clickResponse(page, 'Создать прогон', '/runs')
    assert.equal(run.policy, policy)
    assert.equal(run.seed, seed)
    assert.equal(run.scenario_id, scenarioId)
    return run
  }

  const fixed = await create('FIXED')
  const snapshotPath = `/runs/${fixed.id}/snapshot`
  await page.getByRole('button', { name: 'Сравнение', exact: true }).click()
  assert.ok(await page.getByRole('button', { name: 'Сравнить', exact: true }).isDisabled())
  await page.getByRole('button', { name: 'Диспетчер', exact: true }).click()
  await clickResponse(page, 'Запустить', '/control')
  await page.getByText('Поток событий', { exact: true }).waitFor()
  await clickResponse(page, 'Пауза', '/control')

  await until('A5 не передал sequence ID в потоке', () => delivered.size > 0)
  cut = true
  for (const response of streams) response.destroy()
  for (const controller of upstreamStreams) controller.abort()
  await page.getByText(/Опрос API/).waitFor()
  await until('Во время разрыва нет опроса снимка', () => pollRequests.includes('/api/v1' + snapshotPath))
  const advancedWhileCut = await fetch(new URL(`/api/v1/runs/${fixed.id}/advance`, api), {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ simulation_seconds: 60 }),
  })
  assert.ok(advancedWhileCut.ok, `Шаг во время разрыва: HTTP ${advancedWhileCut.status}`)
  const before = await advancedWhileCut.json()
  const formattedTime = new Intl.DateTimeFormat('ru-RU', {
    dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Bishkek',
  }).format(new Date(before.simulation_time))
  await page.locator('.header-status').getByText(formattedTime, { exact: true }).waitFor()
  cut = false
  await page.getByText('Поток событий', { exact: true }).waitFor()
  await until('SSE не переподключился с Last-Event-ID', () => resumed.some((id) => delivered.has(id)))
  const marker = (vehicleId) => page.locator(`[data-vehicle-id=${JSON.stringify(vehicleId)}]`)
  let moved = false
  let boarding = false
  let alighting = false
  let accepted
  let acceptedSequence
  let snapshot = before
  for (let step = 0; step < 240 && snapshot.status !== 'completed'; step++) {
    const tracked = snapshot.vehicles.find((vehicle) => vehicle.position)
    const previousTransform = tracked && await marker(tracked.vehicle_id).evaluate((element) => element.style.transform).catch(() => '')
    const previous = snapshot
    snapshot = await clickResponse(page, 'Шаг +60 с', '/advance')
    assert.ok(snapshot.sequence >= previous.sequence)
    const next = tracked && snapshot.vehicles.find((vehicle) => vehicle.vehicle_id === tracked.vehicle_id)
    if (next?.position && JSON.stringify(tracked.position) !== JSON.stringify(next.position) && previousTransform) {
      await until('Координаты изменились, маркер остался на месте', async () => (await marker(next.vehicle_id).evaluate((element) => element.style.transform)) !== previousTransform)
      moved = true
    }

    for (const row of snapshot.measurements) {
      const bus = snapshot.vehicles.find((vehicle) => vehicle.vehicle_id === row.vehicle_id && vehicle.trip_id === row.trip_id)
      const oldBus = previous.vehicles.find((vehicle) => vehicle.vehicle_id === row.vehicle_id && vehicle.trip_id === row.trip_id)
      if (!bus?.position || oldBus?.load.value === bus.load.value || bus.load.value == null || row.load_after.value !== bus.load.value) continue
      if (Date.parse(row.arrival_at) <= Date.parse(previous.simulation_time)) continue
      const label = `Автобус ${bus.vehicle_id}, ${bus.load.value} из ${bus.capacity} пасс.`
      await page.getByRole('button', { name: label, exact: true }).waitFor()
      boarding ||= row.boardings.value > 0
      alighting ||= row.alightings.value > 0
    }

    if (!accepted && snapshot.status !== 'completed') {
      const { items } = await apiJson(`/runs/${fixed.id}/recommendations`)
      const recommendation = items.find(({ kind, status }) => status === 'available' && ['HOLD', 'DISPATCH_RESERVE', 'SHORT_TURN'].includes(kind))
      if (recommendation) {
        const option = page.locator('.decision-option').filter({ hasText: recommendation.reason }).first()
        await option.getByRole('button', { name: 'Принять', exact: true }).click()
        accepted = await clickResponse(page, 'Подтвердить', '/decisions')
        assert.equal(accepted.recommendation_id, recommendation.id)
        assert.equal(accepted.choice, 'accept')
        acceptedSequence = snapshot.sequence
      }
    }
  }

  assert.ok(moved && boarding && alighting, 'На карте должны отразиться движение и изменения загрузки после посадки и высадки.')
  assert.equal(snapshot.status, 'completed')
  assert.ok(accepted, 'В сценарии не появилась исполнимая рекомендация.')
  const events = []
  let cursor = acceptedSequence
  for (;;) {
    const page = await apiJson(`/runs/${fixed.id}/events?after=${cursor}`)
    events.push(...page.items)
    if (page.next_after == null) break
    assert.ok(page.next_after > cursor)
    cursor = page.next_after
  }
  assert.ok(events.some(({ sequence, payload }) => {
    const update = payload.decision ?? payload
    return sequence > acceptedSequence && (update.decision_id ?? update.id) === accepted.id && update.execution_status === 'applied'
  }), 'В будущих событиях нет применения решения.')
  await page.locator('.decision-journal').getByText('Принято · Исполнено', { exact: true }).waitFor()

  await page.getByRole('button', { name: 'Анализ', exact: true }).click()
  await page.getByText(`Прогон · ${fixed.id}`, { exact: true }).waitFor()
  const runs = [fixed]
  for (const policy of policies.slice(1)) {
    const run = await create(policy)
    runs.push(run)
    await page.getByLabel('Скорость', { exact: true }).selectOption('100')
    await clickResponse(page, 'Запустить', '/control')
    await page.getByText(/^Завершён ·/).waitFor({ timeout: 180000 })
  }

  await page.getByRole('button', { name: 'Сравнение', exact: true }).click()
  const result = await clickResponse(page, 'Сравнить', '/comparisons')
  assert.equal(result.comparable, true)
  assert.deepEqual(new Set(result.runs.map(({ run_id }) => run_id)), new Set(runs.map(({ id }) => id)))
  assert.equal(result.manifest_hash, fixed.manifest_hash)
  const table = page.getByRole('table', { name: 'Итоговые показатели сервера' })
  await table.waitFor()
  const formatter = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
  const busHours = runs.map(({ id }) => formatter.format(result.runs.find(({ run_id }) => run_id === id).bus_hours))
  assert.deepEqual(await table.getByRole('row', { name: /Затраты/ }).getByRole('cell').allTextContents(), busHours)
  console.log('B5 E2E: production UI, A5, движение, посадка и высадка, решение, восстановление SSE и сравнение.')
} finally {
  await browser?.close()
  proxy.closeAllConnections()
  proxy.close()
}
