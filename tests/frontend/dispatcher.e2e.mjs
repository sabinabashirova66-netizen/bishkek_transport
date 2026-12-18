import { signIn } from './workspace-login.mjs'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../../apps/web/package.json', import.meta.url))
const { chromium } = require('playwright')
const browser = await chromium.launch({
  executablePath: process.env.DISPATCHER_CHROMIUM || '/usr/bin/chromium',
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const baseURL = process.env.DISPATCHER_WEB_URL || 'http://127.0.0.1:5173'

async function request(page, path, data) {
  const response = await page.request.fetch('/api/v1' + path, { method: data ? 'POST' : 'GET', data })
  assert.ok(response.ok(), await response.text())
  return response.json()
}

try {
  for (const width of [1440, 390]) {
    const narrow = width < 500
    const page = await browser.newPage({ baseURL, viewport: { width, height: 1000 }, isMobile: narrow, hasTouch: narrow })
    await signIn(page.request)
    const errors = []
    const apiDecisions = []
    page.on('pageerror', (error) => errors.push(error.message))
    page.on('request', (request) => {
      if (request.method() === 'POST' && request.url().endsWith('/decisions')) apiDecisions.push(request)
    })
    const external = []
    await page.route('**/*', (route) => {
      if (new URL(route.request().url()).origin === new URL(baseURL).origin) return route.continue()
      external.push(route.request().url())
      return route.abort('blockedbyclient')
    })
    const cityMap = page.waitForResponse((response) => new URL(response.url()).pathname === '/data/map/bishkek.geojson')
    await page.goto('/')
    const basemap = await cityMap
    assert.ok(basemap.ok())
    const { features } = await basemap.json()
    const layers = new Set(features.map((feature) => feature.properties.kind))
    for (const kind of ['road', 'park', 'waterway', 'rail']) assert.ok(layers.has(kind), kind)
    await page.getByRole('heading', { name: 'На какой линии нужна помощь?' }).waitFor()
    const overview = page.locator('.line-overview')
    assert.equal(await overview.locator('.line-card').count(), 2)
    for (const card of await overview.locator('.line-card').all()) {
      assert.deepEqual(await card.locator('dt').allTextContents(), ['Интервал', 'Загрузка', 'На линии', 'Доступный резерв'])
    }
    await page.getByRole('button', { name: /31У Ак-Жар/ }).click()
    await page.getByText('Линия работает стабильно. Вмешательство не требуется.').waitFor()
    await page.getByRole('button', { name: /Дефицит вместимости/ }).click()
    assert.match(await page.locator('.line-cause').innerText(), /Витебская → Улица Фере[\s\S]+№ 3203[\s\S]+11 пассажиров/)
    const reserve = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Выпустить резерв' }) })
    const transfer = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Перевести автобус на другую линию' }) })
    await transfer.getByText('Прогноз при переводе · 30 минут').click()
    assert.match(await transfer.innerText(), /Автобус № 3105[\s\S]+31У Ак-Жар — Витебская → 32У Витебская — ЦУМ[\s\S]+Улица Витебская/)
    assert.match(await transfer.innerText(), /машин 5 → 4[\s\S]+машин 3 → 4[\s\S]+при минимуме 5/)
    assert.equal(await transfer.getByRole('button', { name: 'Перевести автобус' }).isDisabled(), true)
    await transfer.getByText('Прогноз при переводе · 30 минут').click()
    await page.locator('.live-map canvas').waitFor()
    await page.locator('.map-loading').waitFor({ state: 'hidden' })
    await page.locator('.training-pin.stable').filter({ hasText: '64%' }).waitFor()
    await page.locator('.training-pin.critical').filter({ hasText: '100%' }).waitFor()
    await page.getByRole('button', { name: 'Весь маршрут' }).click()
    assert.deepEqual(external, [])
    if (process.env.DISPATCHER_SCREENSHOTS) {
      await page.evaluate(() => window.scrollTo(0, 0))
      await page.screenshot({ path: `${process.env.DISPATCHER_SCREENSHOTS}/dispatcher-${width}.png`, fullPage: true })
    }
    await page.getByRole('button', { name: /Точка перехода · Улица Витебская/ }).click()
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-labelledby') === 'transfer-title')
    await page.getByRole('button', { name: /Автобус № 3203, дефицит вместимости/ }).click()
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-labelledby') === 'actions-title')
    const viewport = await page.evaluate(() => ({
      width: document.documentElement.scrollWidth,
      overflow: [...document.querySelectorAll('body *')].filter((node) =>
        node.getBoundingClientRect().right > innerWidth && !node.closest('.live-map'))
        .slice(0, 12).map((node) => node.className),
    }))
    assert.equal(viewport.width, width, JSON.stringify(viewport.overflow))
    const map = await page.locator('.map-card').boundingBox()
    const actions = await page.locator('.dispatcher-actions').boundingBox()
    assert.ok(narrow ? actions.y < map.y : actions.x > map.x)
    await reserve.getByRole('button', { name: 'Выпустить резерв в демо' }).click()
    await reserve.getByRole('status').waitFor()
    const affected = overview.locator('[data-tone=critical]')
    assert.deepEqual(await affected.locator('dd').allTextContents(), ['12 мин', '100%', '4', '0'])
    assert.equal(apiDecisions.length, 0)
    assert.deepEqual(errors, [])
    await page.close()
  }

  const page = await browser.newPage({ baseURL, viewport: { width: 1440, height: 1000 } })
  await signIn(page.request)
  const external = []
  await page.route('**/*', (route) => {
    if (new URL(route.request().url()).origin === new URL(baseURL).origin) return route.continue()
    external.push(route.request().url())
    return route.abort('blockedbyclient')
  })
  const stableRun = await request(page, '/runs', { scenario_id: 'a7-headway', policy: 'FIXED', seed: 42,
    overrides: { alternating_delay_seconds: 0 } })
  const stablePath = '/runs/' + stableRun.id
  const stable = await request(page, stablePath + '/advance', { simulation_seconds: 720 })
  assert.equal(stable.road_delays.length, 0)
  assert.equal(stable.alerts.length, 0)
  assert.ok(stable.measurements.some((item) => item.headway_minutes.value === 4))
  await page.goto('/?run_id=' + stableRun.id)
  await page.getByText('Активных предупреждений нет', { exact: true }).waitFor()
  await page.getByText('Задержек на маршруте нет', { exact: true }).waitFor()

  const trafficRun = await request(page, '/runs', { scenario_id: 'a7-headway', policy: 'FIXED', seed: 42 })
  const trafficPath = '/runs/' + trafficRun.id
  const traffic = await request(page, trafficPath + '/advance', { simulation_seconds: 720 })
  assert.ok(traffic.road_delays.some(({ base_seconds, extra_seconds }) => base_seconds === 102 && extra_seconds === 135))
  const headways = traffic.measurements.filter((m) => m.stop_id === 'stop-akzhar-3rd-street')
    .map((m) => m.headway_minutes.value).filter((value) => value !== null).map((value) => Math.round(value * 60))
  assert.deepEqual(headways.slice(-2), [379, 103])
  await page.goto('/?run_id=' + trafficRun.id)
  await page.getByText(/1 мин 42 с → 3 мин 57 с/).waitFor()
  await page.getByText(/Интервалы на остановке · 6 мин 19 с и 1 мин 43 с/).waitFor()
  await page.locator('.live-map canvas').waitFor()
  await page.locator('.map-loading').waitFor({ state: 'hidden' })
  if (process.env.DISPATCHER_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.DISPATCHER_SCREENSHOTS}/dispatcher-1440-traffic.png` })
    await page.setViewportSize({ width: 390, height: 844 })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390)
    await page.screenshot({ path: `${process.env.DISPATCHER_SCREENSHOTS}/dispatcher-390-traffic.png` })
    await page.setViewportSize({ width: 1440, height: 1000 })
  }
  assert.deepEqual(external, [])
  await request(page, trafficPath + '/control', { action: 'pause' })
  let hold
  for (let minute = 12; minute < 60 && !hold; minute++) {
    await request(page, trafficPath + '/advance', { simulation_seconds: 60 })
    const { items } = await request(page, trafficPath + '/recommendations')
    hold = items.find((item) => item.kind === 'HOLD' && item.status === 'available')
  }
  assert.ok(hold, 'Ожидалось удержание при подтверждённом сбое интервалов')
  const holdOption = page.locator(`[data-recommendation-id="${hold.id}"]`)
  await holdOption.getByText('Удержание для выравнивания короткого интервала.', { exact: true }).waitFor()
  assert.ok(await holdOption.getByRole('button', { name: 'Принять', exact: true }).isEnabled())
  console.log(JSON.stringify({ stable: stableRun.id, traffic: trafficRun.id, headways, hold: hold.reason }))
  const run = await request(page, '/runs', { scenario_id: 'a7-overload', policy: 'FIXED', seed: 42 })
  const runPath = '/runs/' + run.id
  await request(page, runPath + '/control', { action: 'run' })
  await request(page, runPath + '/control', { action: 'pause' })
  let reserve
  let snapshot
  for (let step = 0; step < 90 && !reserve; step++) {
    snapshot = await request(page, runPath + '/advance', { simulation_seconds: 60 })
    const { items } = await request(page, runPath + '/recommendations')
    reserve = items.find((item) => item.kind === 'DISPATCH_RESERVE' && item.status === 'available'
      && snapshot.alerts.some((alert) => alert.evidence_ids.some((id) => item.evidence_ids.includes(id))))
  }
  assert.ok(reserve, 'Ожидалась рекомендация выпустить резерв по предупреждению о вместимости')
  await page.goto('/?run_id=' + run.id)
  const option = page.locator(`[data-recommendation-id="${reserve.id}"]`)
  await option.waitFor()
  const alert = snapshot.alerts.find((entry) => entry.evidence_ids.some((id) => reserve.evidence_ids.includes(id)))
  const problem = page.locator('.decision-problem').filter({ has: option })
  await page.locator('.api-line-card [type=button]').nth(snapshot.alerts.indexOf(alert)).click()
  await problem.locator('details[open]').waitFor()
  await page.setViewportSize({ width: 390, height: 844 })
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390)
  await page.locator('.line-cause').getByText(/Автобусы/).waitFor()
  await page.locator('.line-cause').getByText(/Остановки/).waitFor()
  const before = await page.locator('.api-line-card .line-metrics dd').allTextContents()
  assert.deepEqual(before.slice(-2), [String(snapshot.active_vehicle_count), String(snapshot.available_reserve_count)])
  await option.getByRole('button', { name: 'Принять', exact: true }).click()
  const [receipt] = await Promise.all([
    page.waitForResponse((response) => response.url().endsWith('/decisions') && response.request().method() === 'POST'),
    page.getByRole('button', { name: 'Подтвердить', exact: true }).click(),
  ])
  assert.ok(receipt.ok(), await receipt.text())
  const after = await request(page, runPath + '/advance', { simulation_seconds: 60 })
  assert.equal(after.active_vehicle_count, snapshot.active_vehicle_count + 1)
  assert.equal(after.available_reserve_count, snapshot.available_reserve_count - 1)
  await page.locator('.decision-journal').getByText('Принято · Исполнено', { exact: true }).waitFor()
  console.log(JSON.stringify({ overload: run.id, at: snapshot.simulation_time, limitedBoardings: snapshot.measurements.filter((item) => item.boardings.censored).length,
    active: [snapshot.active_vehicle_count, after.active_vehicle_count],
    reserve: [snapshot.available_reserve_count, after.available_reserve_count], reason: reserve.reason }))
  process.stdout.write('Диспетчерская: демо на 1440 и 390 px, ограничения перевода и выпуск резерва через API проверены.\n')
} finally {
  await browser.close()
}
