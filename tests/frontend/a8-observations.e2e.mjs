import { signIn } from './workspace-login.mjs'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../../apps/web/package.json', import.meta.url))
const { chromium } = require('playwright')
const baseUrl = process.env.A8_WEB_URL ?? 'http://127.0.0.1:5173'
const browser = await chromium.launch({
  executablePath: process.env.A8_CHROMIUM || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const createButton = 'Создать прогон'
const sourceLabels = {
  door_counters: 'Счётчики дверей',
  fare: 'Карточные события · данные симуляции',
  none: 'Источник недоступен',
}
const qualityLabels = { high: 'высокое', medium: 'среднее', low: 'низкое', insufficient_data: 'недостаточно данных' }

async function createRun(page, status) {
  const [response] = await Promise.all([
    page.waitForResponse((response) => new URL(response.url()).pathname === '/api/v1/runs'
      && response.request().method() === 'POST'),
    page.getByRole('button', { name: createButton, exact: true }).click(),
  ])
  assert.equal(response.status(), status, await response.text())
  return [response.request().postDataJSON(), await response.json()]
}

try {
  const page = await browser.newPage({ baseURL: baseUrl })
  await signIn(page.request)
  await page.goto(baseUrl)
  const scenario = page.getByLabel('Сценарий', { exact: true })
  await scenario.selectOption('a7-overload')
  const input = (name) => page.locator(`[name="${name}"]`)

  await input('capacity').fill('0')
  const [, invalidCapacity] = await createRun(page, 422)
  await page.locator('#run-error-capacity').waitFor()
  assert.equal(await input('capacity').getAttribute('aria-invalid'), 'true')
  assert.ok(invalidCapacity.details.field_errors.capacity)
  await input('capacity').fill('32')
  await input('demand_passengers_per_hour').fill('20001')
  await input('active_vehicles').fill('99')
  await input('reserve_vehicles').fill('2')
  const [, invalid] = await createRun(page, 422)
  assert.deepEqual(Object.keys(invalid.details.field_errors).sort(),
    ['active_vehicles', 'demand_passengers_per_hour', 'reserve_vehicles'])
  for (const [key, message] of Object.entries(invalid.details.field_errors)) {
    await page.getByText(message, { exact: true }).and(page.locator(`#run-error-${key}`)).waitFor()
    assert.equal(await input(key).getAttribute('aria-invalid'), 'true')
  }

  const cases = [
    ['door', false, 'door_counters', 'complete'],
    ['fare_complete', false, 'fare', 'complete'],
    ['fare_partial', false, 'door_counters', 'complete'],
    ['fare_partial', true, 'fare', 'partial'],
    ['sensor_failure', false, 'none', 'unavailable'],
  ]
  let lastRunId
  for (const [mode, doorFailure, source, coverage] of cases) {
    await scenario.selectOption('a7-overload')
    await input('observation_mode').selectOption(mode)
    const parameters = { demand_passengers_per_hour: 960, capacity: 32, active_vehicles: 4, reserve_vehicles: 2 }
    for (const [key, value] of Object.entries(parameters)) await input(key).fill(String(value))
    if (mode === 'fare_partial') {
      if (!doorFailure) {
        await input('fare_miss_rate').fill('1.2')
        const [, invalidRate] = await createRun(page, 422)
        assert.ok(invalidRate.details.field_errors.fare_miss_rate)
        await page.locator('#run-error-fare_miss_rate').waitFor()
      }
      await input('fare_miss_rate').fill('0.3')
      await input('door_counter_failure').setChecked(doorFailure)
    }
    const [request, run] = await createRun(page, 201)
    assert.deepEqual(request.overrides, {
      ...parameters,
      observation_mode: mode,
      ...((mode === 'door' || mode === 'fare_partial') && { door_counter_failure: doorFailure }),
      ...(mode === 'fare_partial' && { fare_miss_rate: 0.3 }),
    })
    assert.deepEqual(run.overrides, request.overrides)
    const runPath = `/api/v1/runs/${run.id}`
    const persisted = await page.request.get(runPath)
    assert.deepEqual((await persisted.json()).overrides, request.overrides)
    const summary = page.locator('.saved-run-settings')
    for (const [index, value] of Object.values(parameters).entries()) {
      await summary.getByText(String(value), { exact: true }).and(summary.locator('dd').nth(index)).waitFor()
    }

    for (const action of ['run', 'pause']) {
      const control = await page.request.post(runPath + '/control', { data: { action } })
      assert.ok(control.ok(), await control.text())
    }
    const advanced = await page.request.post(runPath + '/advance', { data: { simulation_seconds: 1800 } })
    assert.ok(advanced.ok(), await advanced.text())
    const snapshot = await advanced.json()
    assert.equal(snapshot.status, 'paused')
    assert.ok(snapshot.measurements.length > 0)
    const row = snapshot.measurements.find((row) => row.stop_id === snapshot.measurements[0].stop_id)
    assert.equal(row.observation.primary_source, source)
    assert.equal(row.observation.coverage, coverage)
    const vehicle = snapshot.vehicles.find((vehicle) => vehicle.position && vehicle.load.observed_at)
      ?? snapshot.vehicles.find((vehicle) => vehicle.position && vehicle.trip_id)
    assert.ok(vehicle)
    const marker = page.locator(`[data-vehicle-id="${vehicle.vehicle_id}"]`)
    const load = vehicle.load.value
    assert.equal(load === null, coverage !== 'complete')
    await page.getByText(load === null ? '—' : `${Math.round(load / vehicle.capacity * 100)}%`, { exact: true }).and(marker).waitFor()
    await marker.evaluate((element) => element.click())
    const panel = page.locator('.map-detail-panel')
    await panel.getByText(load === null ? 'Загрузка · Нет данных' : `Занято мест ${Math.round(load / vehicle.capacity * 100)}% · ${load} из ${vehicle.capacity} мест`,
      { exact: true }).waitFor()
    await panel.getByText(new RegExp(sourceLabels[source])).first().waitFor()
    await panel.getByText(new RegExp('Качество: ' + qualityLabels[vehicle.load.confidence])).waitFor()

    await page.getByRole('button', { name: 'Анализ', exact: true }).click()
    await page.locator('.analysis-meta').getByText(qualityLabels[snapshot.data_quality], { exact: true }).waitFor()
    const profile = page.locator('.analysis-card').filter({ has: page.getByRole('heading', { name: 'Загрузка по участкам' }) })
    const point = profile.locator('.analysis-row').first()
    await point.getByText(row.load_after.value === null ? 'Нет данных' : `${row.load_after.value} пасс.`, { exact: true }).waitFor()
    const note = point.locator('.observation-note')
    await note.getByText(new RegExp(sourceLabels[source])).first().waitFor()
    await note.getByText(new RegExp('Качество: ' + qualityLabels[row.load_after.confidence])).waitFor()
    if (row.observation.fare_entries != null) {
      const { fare_entries, fare_exits } = row.observation
      await point.getByText(`Карточные события · данные симуляции: входы ${fare_entries} · выходы ${fare_exits}`).waitFor()
    }
    await page.getByRole('button', { name: 'Диспетчер', exact: true }).click()
    lastRunId = run.id
    console.log(mode, doorFailure, source, coverage)
  }
  const freshPage = await browser.newPage({ baseURL: baseUrl })
  await signIn(freshPage.request)
  await freshPage.goto(new URL(`?run_id=${lastRunId}`, baseUrl).href)
  await freshPage.locator('.saved-run-settings').getByText('Отказ источников', { exact: true }).waitFor()
} finally {
  await browser.close()
}
