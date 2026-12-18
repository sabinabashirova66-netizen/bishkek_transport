import { dispatcherPassword, signIn } from './workspace-login.mjs'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { createRequire } from 'node:module'
import { randomUUID } from 'node:crypto'
import { setTimeout as delay } from 'node:timers/promises'

const api = new URL(process.env.B5_API_URL ?? 'http://127.0.0.1:8000')
const dist = new URL('../../apps/web/dist/', import.meta.url)
const require = createRequire(new URL('../../apps/web/package.json', import.meta.url))
const seed = Number(process.env.B5_SEED ?? 42)
const scenarioId = process.env.B5_SCENARIO_ID
const policies = ['FIXED', 'HEADWAY', 'CAPACITY_AWARE']
const simulationTime = new Intl.DateTimeFormat('ru-RU', {
  dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Bishkek',
})

const auth = await fetch(new URL('/api/v1/session', api), {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ username: 'dispatcher', password: dispatcherPassword }),
})
assert.ok(auth.ok, `Вход диспетчера: HTTP ${auth.status}`)
const cookie = auth.headers.get('set-cookie').split(';', 1)[0]

async function apiJson(path) {
  const url = new URL('/api/v1' + path, api)
  const response = await fetch(url, { headers: { Cookie: cookie }, signal: AbortSignal.timeout(5000) }).catch((error) => {
    throw new Error('API недоступен: ' + url.origin + url.pathname, { cause: error })
  })
  assert.ok(response.ok, `${path}: HTTP ${response.status}`)
  return response.json()
}

async function eventsAfter(runId, cursor) {
  const events = []
  for (;;) {
    const { items, next_after: next } = await apiJson(`/runs/${runId}/events?after=${cursor}`)
    events.push(...items)
    if (next == null) return events
    assert.ok(next > cursor, 'Курсор журнала должен продвигаться')
    cursor = next
  }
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
const delivered = []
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
    if (cut && stream) { res.writeHead(200, { 'Content-Type': 'text/event-stream' }); res.end(); return }
    if (cut && path.endsWith('/snapshot')) pollRequests.push(path)
    const controller = new AbortController()
    res.on('close', () => controller.abort())
    const incoming = {
      ...(req.headers.cookie ? { Cookie: req.headers.cookie } : {}),
      ...(req.headers['content-type'] ? { 'Content-Type': req.headers['content-type'] } : {}),
      ...(req.headers['idempotency-key'] ? { 'Idempotency-Key': req.headers['idempotency-key'] } : {}),
      ...(req.headers['last-event-id'] ? { 'Last-Event-ID': req.headers['last-event-id'] } : {}),
    }
    const upstream = await fetch(new URL(req.url, api), {
      method: req.method, headers: incoming, signal: controller.signal,
      ...(req.method === 'POST' && { body: req, duplex: 'half' }),
    })
    const setCookie = upstream.headers.get('set-cookie')
    res.writeHead(upstream.status, {
      'Content-Type': upstream.headers.get('content-type') ?? 'application/json',
      ...(setCookie ? { 'Set-Cookie': setCookie } : {}),
    })
    res.flushHeaders()
    const replay = stream && upstream.ok && incoming['Last-Event-ID']
      ? { cursor: Number(incoming['Last-Event-ID']), ids: [] }
      : undefined
    if (stream) {
      if (replay) resumed.push(replay)
      streams.add(res)
      upstreamStreams.add(controller)
    }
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
          if (id) {
            delivered.push(Number(id))
            replay?.ids.push(Number(id))
          }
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

async function checkLayout(page, width, selectors) {
  await page.setViewportSize({ width, height: 768 })
  const overflow = await page.evaluate((elements) => {
    const boxes = [document.documentElement, ...elements.map((selector) => document.querySelector(selector))]
    return boxes.map((box) => box ? box.scrollWidth - box.clientWidth : Infinity)
  }, selectors)
  assert.ok(overflow.every((value) => value <= 1), 'Горизонтальное обрезание на ширине ' + width + ': ' + overflow)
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
  const page = await browser.newPage({ baseURL: 'http://127.0.0.1:' + proxy.address().port, viewport: { width: 1440, height: 768 }, serviceWorkers: 'block' })
  page.setDefaultTimeout(15000)
  const frontend = 'http://127.0.0.1:' + proxy.address().port
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.startsWith('/api/v1/') && response.status() >= 500) {
      console.error('Ошибка прокси/API:', response.status(), new URL(response.url()).pathname)
    }
  })
  const externalRequests = []
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url())
    if (!['http:', 'https:'].includes(url.protocol) || url.origin === frontend) return route.continue()
    externalRequests.push(url.href)
    return route.abort()
  })
  const streetsLoaded = page.waitForResponse((response) => new URL(response.url()).pathname === '/data/map/bishkek.geojson')
  await signIn(page.request)
  await page.goto(frontend)
  const streets = await streetsLoaded
  assert.ok(streets.ok(), 'Локальный файл улиц не загрузился')
  assert.ok((await streets.json()).features.length > 0)
  const map = page.locator('.live-map-wrap')
  await map.locator('canvas').waitFor()
  await map.locator('.map-loading').waitFor({ state: 'hidden' })
  await map.getByText('ул. Ибраимова', { exact: true }).waitFor()
  const credit = page.getByRole('link', { name: /OpenStreetMap.*ODbL/ })
  await credit.waitFor()
  for (const width of [390, 1440]) {
    await checkLayout(page, width, ['.map-card', '.run-controls'])
    const [mapBox, creditBox] = await Promise.all([map.boundingBox(), credit.boundingBox()])
    assert.ok(mapBox && creditBox && creditBox.y >= mapBox.y + mapBox.height - 1, 'Атрибуция перекрывает карту на ширине ' + width)
  }
  assert.deepEqual(externalRequests, [], 'При отрисовке карты были запросы за пределы локального сервера')
  async function create(policy) {
    try {
      await page.getByLabel('Сценарий', { exact: true }).selectOption(scenarioId)
    } catch (error) {
      const errors = await page.getByRole('alert').allTextContents()
      throw new Error(`Не удалось выбрать сценарий ${scenarioId}: ${errors.join(' ')}`, { cause: error })
    }
    await page.getByLabel('Начальное число (seed)', { exact: true }).fill(String(seed))
    await page.getByLabel('Политика', { exact: true }).selectOption(policy)
    const run = await clickResponse(page, 'Создать прогон', '/runs')
    assert.equal(run.policy, policy)
    assert.equal(run.seed, seed)
    assert.equal(run.scenario_id, scenarioId)
    return run
  }

  const fixed = await create('FIXED')
  await page.locator('.recommendation-card').waitFor()
  for (const width of [390, 1440]) {
    await checkLayout(page, width, ['.map-card', '.recommendation-card', '.run-controls'])
  }
  const snapshotPath = `/runs/${fixed.id}/snapshot`
  await page.getByRole('button', { name: 'Сравнение', exact: true }).click()
  assert.ok(await page.getByRole('button', { name: 'Сравнить', exact: true }).isDisabled())
  await page.getByRole('button', { name: 'Диспетчер', exact: true }).click()
  await clickResponse(page, 'Запустить', '/control')
  await page.getByText('Поток событий', { exact: true }).waitFor()
  await page.getByLabel('Скорость', { exact: true }).selectOption('2')
  const spedUp = await clickResponse(page, 'Применить скорость', '/control')
  assert.equal(spedUp.speed, 2)
  assert.equal(spedUp.status, 'running')
  await clickResponse(page, 'Пауза', '/control')

  await until('A5 не передал sequence ID в потоке', () => delivered.length > 0)
  cut = true
  const deliveredBeforeCut = new Set(delivered)
  const cutoff = delivered.at(-1)
  for (const response of streams) response.destroy()
  for (const controller of upstreamStreams) controller.abort()
  await page.getByText(/Опрос API/).waitFor()
  await until('Во время разрыва нет опроса снимка', () => pollRequests.includes('/api/v1' + snapshotPath))
  const advancedWhileCut = await fetch(new URL(`/api/v1/runs/${fixed.id}/advance`, api), {
    method: 'POST', headers: { 'Content-Type': 'application/json', Cookie: cookie }, body: JSON.stringify({ simulation_seconds: 60 }),
  })
  assert.ok(advancedWhileCut.ok, `Шаг во время разрыва: HTTP ${advancedWhileCut.status}`)
  const before = await advancedWhileCut.json()
  const missed = (await eventsAfter(fixed.id, cutoff))
    .map(({ sequence }) => sequence)
    .filter((sequence) => sequence <= before.sequence)
  assert.ok(missed.length > 0, 'Шаг во время обрыва должен создать события для воспроизведения')
  const formattedTime = simulationTime.format(new Date(before.simulation_time))
  await page.locator('.header-status').getByText(formattedTime, { exact: true }).waitFor()
  cut = false
  await page.getByText('Поток событий', { exact: true }).waitFor()
  const replay = await until('SSE не воспроизвёл пропущенные события по Last-Event-ID', () =>
    resumed.find(({ cursor, ids }) => deliveredBeforeCut.has(cursor) && ids.includes(missed.at(-1))))
  assert.ok(replay.ids.every((id) => id > replay.cursor), 'SSE должен продолжить после Last-Event-ID')
  assert.deepEqual(replay.ids.filter((id) => id > cutoff && id <= before.sequence), missed,
    'SSE должен воспроизвести пропущенные события по порядку')
  const marker = (vehicleId) => page.locator(`[data-vehicle-id=${JSON.stringify(vehicleId)}]`)
  let moved = false
  let boarding = false
  let alighting = false
  let accepted
  let acceptedSequence
  let acceptedKind
  let snapshot = before
  for (let step = 0; step < 240 && snapshot.status !== 'completed'; step++) {
    const tracked = snapshot.vehicles.find((vehicle) => vehicle.position)
    const previousTransform = tracked && await marker(tracked.vehicle_id).evaluate((element) => element.style.transform).catch(() => '')
    const previous = snapshot
    snapshot = await clickResponse(page, 'Шаг +60 с', '/advance')
    assert.ok(snapshot.sequence >= previous.sequence)
    for (const { vehicle_id: id, load, capacity } of snapshot.vehicles) {
      if (load.value != null) assert.ok(load.value >= 0 && load.value <= capacity, `Загрузка ${id} за пределами вместимости`)
    }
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
      const ratio = Math.round(bus.load.value / bus.capacity * 100)
      await until('Загрузка на маркере не обновилась', async () =>
        (await marker(bus.vehicle_id).getAttribute('aria-label'))?.endsWith(
          `занято ${ratio}% мест · ${bus.load.value} из ${bus.capacity}`))
      boarding ||= row.boardings.value > 0
      alighting ||= row.alightings.value > 0
    }

    if (!accepted && snapshot.status !== 'completed') {
      const { items } = await apiJson(`/runs/${fixed.id}/recommendations`)
      const recommendation = items.find(({ kind, status }) => status === 'available' && ['HOLD', 'DISPATCH_RESERVE', 'SHORT_TURN'].includes(kind))
      if (recommendation) {
        const option = page.locator(`[data-recommendation-id=${JSON.stringify(recommendation.id)}]`)
        await option.waitFor()
        for (const width of [390, 1440]) {
          await checkLayout(page, width, ['.recommendation-card', '.decision-option'])
        }
        const expiry = Date.parse(recommendation.expires_at)
        assert.ok(Number.isFinite(expiry), 'A5 вернул неверный expires_at')
        assert.ok(Array.isArray(recommendation.evidence_ids) && recommendation.evidence_ids.every((id) => typeof id === 'string'))
        await option.getByText('Прогноз и ограничения', { exact: true }).click()
        await option.getByText(`Действует до ${simulationTime.format(expiry)} по времени сценария`, { exact: false }).waitFor()
        const linkedAlert = snapshot.alerts.find(({ id }) => recommendation.evidence_ids.includes(id))
        if (linkedAlert) {
          const problem = page.locator('.decision-problem').filter({ hasText: linkedAlert.message })
            .filter({ has: option })
          await problem.getByText('Доказательства', { exact: true }).click()
          assert.ok(await problem.locator('details[open]').isVisible())
        }
        await option.getByRole('button', { name: 'Принять', exact: true }).click()
        const [receipt] = await Promise.all([
          waitResponse(page, '/decisions', 'POST'),
          page.getByRole('button', { name: 'Подтвердить', exact: true }).click(),
        ])
        assert.ok(receipt.ok(), `POST decisions: HTTP ${receipt.status()}: ${await receipt.text()}`)
        accepted = await receipt.json()
        assert.equal(accepted.recommendation_id, recommendation.id)
        assert.equal(accepted.choice, 'accept')
        acceptedSequence = snapshot.sequence
        acceptedKind = recommendation.kind
        const request = receipt.request()
        const key = request.headers()['idempotency-key']
        const body = request.postDataJSON()
        assert.ok(key, 'UI отправляет Idempotency-Key')
        const decisionUrl = new URL(new URL(request.url()).pathname, api)
        const retry = await fetch(decisionUrl, {
          method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key, Cookie: cookie },
          body: JSON.stringify(body), signal: AbortSignal.timeout(5000),
        })
        if (!retry.ok) assert.fail(`Повтор с исходным ключом: HTTP ${retry.status}: ${await retry.text()}`)
        assert.deepEqual(await retry.json(), accepted)
        const conflict = await fetch(decisionUrl, {
          method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': randomUUID(), Cookie: cookie },
          body: JSON.stringify({ ...body, choice: 'reject' }), signal: AbortSignal.timeout(5000),
        })
        assert.equal(conflict.status, 409, `Повторное решение по той же рекомендации: ${await conflict.text()}`)
      }
    }
  }

  assert.ok(moved && boarding && alighting, 'На карте должны отразиться движение и изменения загрузки после посадки и высадки.')
  assert.equal(snapshot.status, 'completed')
  assert.ok(accepted, 'В сценарии не появилась исполнимая рекомендация.')
  const events = await eventsAfter(fixed.id, acceptedSequence)
  assert.ok(events.some(({ sequence, payload }) => {
    const update = payload.decision ?? payload
    return sequence > acceptedSequence && (update.decision_id ?? update.id) === accepted.id && update.execution_status === 'applied'
  }), 'В будущих событиях нет применения решения.')
  const journalEntry = page.locator(`.decision-journal [data-decision-id=${JSON.stringify(accepted.id)}]`)
  await journalEntry.getByText(acceptedKind === 'HOLD' ? 'Исполнение · Исполнено' : 'Принято · Исполнено',
    { exact: true }).waitFor()
  await page.getByText('Приём решений по этому прогону закрыт.', { exact: true }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Шаг +60 с', exact: true }).count(), 0)
  assert.equal(await page.locator('.decision-actions button:enabled').count(), 0)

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
  assert.equal(result.scenario_id, scenarioId)
  assert.equal(result.seed, seed)
  assert.deepEqual(new Set(result.runs.map(({ run_id }) => run_id)), new Set(runs.map(({ id }) => id)))
  assert.ok(result.manifest_hash)
  for (const run of runs) {
    assert.equal(run.manifest_hash, result.manifest_hash)
    assert.deepEqual(await apiJson(`/runs/${run.id}/metrics`), result.runs.find(({ run_id }) => run_id === run.id))
  }
  const [download] = await Promise.all([
    page.waitForEvent('download'), page.getByRole('button', { name: 'Скачать сравнение JSON' }).click(),
  ])
  assert.equal(download.suggestedFilename(), `comparison-${result.id}.json`)
  assert.deepEqual(JSON.parse(await readFile(await download.path(), 'utf8')), result)
  const table = page.getByRole('table', { name: 'Итоговые показатели сервера' })
  await table.waitFor()
  for (const width of [1440, 390]) {
    await checkLayout(page, width, ['.comparison-workspace'])
    const tableRegion = page.getByRole('region', { name: 'Итоговые показатели сервера' })
    const scrollable = await tableRegion.evaluate((region) => {
      region.scrollLeft = region.scrollWidth
      return region.scrollLeft > 0
    })
    assert.equal(scrollable, width === 390, 'Прокрутка таблицы на ширине ' + width)
  }
  const formatter = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
  const busHours = runs.map(({ id }) => formatter.format(result.runs.find(({ run_id }) => run_id === id).bus_hours))
  assert.deepEqual(await table.getByRole('row', { name: /Затраты/ }).getByRole('cell').allTextContents(), busHours)
  console.log('B5 E2E: A5, карта без внешних запросов, 1440 и 390 px, движение, посадка и высадка, решение, скорость, SSE и сравнение.')
} finally {
  await browser?.close()
  proxy.closeAllConnections()
  proxy.close()
}
