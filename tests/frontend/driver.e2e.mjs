import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../../apps/web/package.json', import.meta.url))
const { chromium } = require('playwright')
const browser = await chromium.launch({
  executablePath: process.env.DRIVER_CHROMIUM || '/usr/bin/chromium',
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const page = await browser.newPage({
  baseURL: process.env.DRIVER_WEB_URL || 'http://127.0.0.1:5173',
  viewport: { width: 390, height: 844 },
  isMobile: true,
  hasTouch: true,
})
const pageErrors = []
page.on('pageerror', (error) => pageErrors.push(error.message))
const button = (name) => page.getByRole('button', { name, exact: true })
const exact = (label) => page.getByText(label, { exact: true })
const confirm = () => button('Подтвердить получение')
async function request(path, data, headers) {
  const response = await page.request.fetch('/api/v1' + path, {
    method: data ? 'POST' : 'GET', data, headers,
  })
  assert.ok(response.ok(), await response.text())
  return response.json()
}
async function noOverflow() {
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390)
}
async function waitForConfirmationEnabled() {
  await page.waitForFunction(() => {
    const control = document.querySelector('.driver-confirm')
    return control && !control.disabled
  })
}

try {
  await page.goto('/')
  await page.getByRole('heading', { name: 'Карта линий' }).waitFor()
  await page.locator('.live-map canvas').waitFor()
  await page.getByLabel('Сценарий', { exact: true }).waitFor()
  await button('Сравнение').click()
  await page.getByRole('heading', { name: 'Эксперимент политик' }).waitFor()
  await button('Каталог прогонов').click()
  await page.getByRole('heading', { name: 'Каталог прогонов' }).waitFor()
  await button('Водитель').click()
  await exact('Демонстрационные данные').waitFor()
  await exact('Следуйте по маршруту').waitFor()
  assert.equal(await button('Каталог прогонов').count(), 0)
  await noOverflow()
  await button('Открыть').click()
  await exact('Демонстрационная команда').waitFor()
  assert.equal(await confirm().isDisabled(), true)
  await button('Смоделировать остановку').click()
  await waitForConfirmationEnabled()
  await noOverflow()
  await confirm().click()
  await exact('Получение подтверждено').waitFor()
  await page.reload()
  await exact('Получение подтверждено').waitFor()

  const run = await request('/runs', { scenario_id: 'a7-headway', policy: 'FIXED', seed: 42 })
  const path = '/runs/' + run.id
  await request(path + '/control', { action: 'run' })
  await request(path + '/control', { action: 'pause' })
  let decision
  for (let step = 0; step < 119 && !decision; step++) {
    await request(path + '/advance', { simulation_seconds: 60 })
    const { items } = await request(path + '/recommendations')
    const hold = items.find(({ kind, status }) => kind === 'HOLD' && status === 'available')
    if (hold) {
      decision = await request(path + '/decisions',
        { recommendation_id: hold.id, choice: 'accept', actor: 'driver-browser-check' },
        { 'Idempotency-Key': 'driver-browser-check' })
    }
  }
  assert.ok(decision, 'Ожидалось доступное удержание в сценарии сбоя интервалов')
  const snapshot = await request(path + '/snapshot')
  assert.equal(snapshot.target_headway_seconds, 240)
  const command = snapshot.driver_holds.find((hold) => hold.id === decision.id)
  assert.ok(command)
  await page.goto('/?mode=driver&run_id=' + run.id)
  await exact('Данные симуляции').waitFor()
  await page.getByLabel('Автобус').selectOption(command.vehicle_id)
  await exact('31').waitFor()
  assert.match(await page.locator('.driver-interval dd').first().innerText(), /4мин 00с/)
  const observed = snapshot.vehicles.find((bus) => bus.vehicle_id === command.vehicle_id)
  const network = await request('/network')
  await page.locator('.driver-stop').getByText(network.stops.find((stop) => stop.id === observed.next_stop_id).name, { exact: true }).waitFor()
  await button('Открыть').click()
  assert.equal(await confirm().isDisabled(), true)
  let stopped = false
  for (let i = 0; i < 90 && !stopped; i++) {
    const next = await request(path + '/advance', { simulation_seconds: 5 })
    stopped = next.vehicles.some((bus) => bus.vehicle_id === command.vehicle_id && bus.stopped_at_id === command.stop_id)
  }
  assert.ok(stopped, 'Автобус должен прибыть к указанной остановке')
  await waitForConfirmationEnabled()
  const arrived = await request(path + '/snapshot')
  const measurement = arrived.measurements.findLast((row) =>
    row.vehicle_id === command.vehicle_id && row.stop_id === command.stop_id)
  assert.ok(Number.isFinite(measurement?.headway_minutes.value))
  const seconds = Math.round(measurement.headway_minutes.value * 60)
  const interval = `${Math.floor(seconds / 60)}мин ${String(seconds % 60).padStart(2, '0')}с`
  assert.equal(await page.locator('.driver-interval dd').last().innerText(), interval)
  await confirm().click()
  await exact('Получение подтверждено').waitFor()
  await exact('Оставайтесь на остановке').waitFor()
  const after = await request(path + '/advance', { simulation_seconds: 120 })
  assert.ok(!after.driver_holds.some((hold) => hold.id === command.id))
  await exact('Следуйте по маршруту').waitFor()
  await noOverflow()
  await button('Режим Диспетчер').click()
  await page.getByRole('heading', { name: 'Карта направления' }).waitFor()
  assert.ok(page.url().includes('run_id=' + run.id))
  assert.deepEqual(pageErrors, [])
  console.log('Chromium 390 px: режимы, карта, каталог, сравнение, демонстрация и команда реальной симуляции проверены.')
} finally {
  await browser.close()
}
