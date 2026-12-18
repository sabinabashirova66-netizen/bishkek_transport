import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { dispatcherPassword, signIn, signInFromPage } from './workspace-login.mjs'

const require = createRequire(new URL('../../apps/web/package.json', import.meta.url))
const { chromium } = require('playwright')
const baseURL = process.env.DRIVER_WEB_URL || 'http://127.0.0.1:5173'
const browser = await chromium.launch({
  executablePath: process.env.DRIVER_CHROMIUM || '/usr/bin/chromium',
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const dispatcher = await browser.newContext({ baseURL })
const driver = await browser.newContext({ baseURL, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
const page = await driver.newPage()
const failures = []
page.on('pageerror', (error) => failures.push(error.message))
const exact = (text) => page.getByText(text, { exact: true })

async function request(context, path, method = 'GET', data, status = 200) {
  const response = await context.request.fetch('/api/v1' + path, { method, data })
  const raw = await response.text()
  assert.equal(response.status(), status, raw)
  return raw ? JSON.parse(raw) : null
}

try {
  await request(driver, '/runs', 'GET', undefined, 401)
  await request(driver, '/driver/snapshot', 'GET', undefined, 401)
  await request(driver, '/session', 'POST', { username: 'driver-02', password: dispatcherPassword }, 401)
  await signIn(dispatcher.request)
  await request(dispatcher, '/driver/snapshot', 'GET', undefined, 403)
  const other = await request(dispatcher, '/runs', 'POST', { scenario_id: 'dispatch-transfer', policy: 'FIXED', seed: 39 }, 201)
  const run = await request(dispatcher, '/runs', 'POST', { scenario_id: 'dispatch-transfer', policy: 'FIXED', seed: 42 }, 201)
  const path = '/runs/' + run.id
  await request(dispatcher, path + '/control', 'POST', { action: 'run' })
  await request(dispatcher, path + '/control', 'POST', { action: 'pause' })
  const snapshot = await request(dispatcher, path + '/advance', 'POST', { simulation_seconds: 240 })
  const bus = snapshot.vehicles.find((item) => item.vehicle_id === 'bus-02')
  const availability = snapshot.command_availability.find((item) => item.vehicle_id === bus.vehicle_id)
  const hold = { kind: 'HOLD', vehicle_id: bus.vehicle_id, trip_id: bus.trip_id, stop_id: availability.hold_stop_id }
  const decision = await request(dispatcher, path + '/driver-commands', 'POST', hold, 201)
  await request(dispatcher, '/driver-assignments/bus-02', 'PUT', { run_id: run.id }, 204)

  await page.goto(`/driver?run_id=${other.id}&vehicle_id=bus-01`)
  await signInFromPage(page, 'driver-02', process.env.AKZHAR_DRIVER_02_PASSWORD || 'Akzhar-driver02-demo')
  await exact('Автобус № 02').waitFor()
  const view = await request(driver, '/driver/snapshot')
  assert.equal(view.run_id, run.id)
  assert.equal(view.vehicle.trip_id, bus.trip_id)
  assert.deepEqual(view.peers.map((item) => item.vehicle_id), ['bus-01'])
  assert.ok(view.peers.every((peer) => !('trip_id' in peer) && !('load' in peer)))
  assert.deepEqual(view.commands.map((item) => item.id), [decision.id])

  await request(driver, '/runs', 'GET', undefined, 403)
  await request(driver, path + '/snapshot', 'GET', undefined, 403)
  await request(driver, path + '/stream', 'GET', undefined, 403)
  await request(driver, path + '/events', 'GET', undefined, 403)
  await request(driver, path + '/advance', 'POST', { simulation_seconds: 60 }, 403)
  await request(driver, path + '/driver-commands', 'POST', hold, 403)
  await request(driver, '/driver-assignments/bus-02', 'PUT', { run_id: other.id }, 403)
  await request(driver, `/runs/${other.id}/driver-commands/${decision.id}/receipt/bus-02`, 'PUT', undefined, 403)
  await request(driver, `${path}/driver-commands/${decision.id}/receipt/bus-01`, 'PUT', undefined, 403)
  await page.goto(`/?run_id=${other.id}&vehicle_id=bus-01`)
  await exact('Автобус № 02').waitFor()
  assert.equal(await page.getByRole('button', { name: 'Каталог прогонов' }).count(), 0)

  let held
  for (let step = 0; step < 60 && !held; step++) {
    const next = await request(dispatcher, path + '/advance', 'POST', { simulation_seconds: 5 })
    held = next.vehicles.find((item) => item.vehicle_id === 'bus-02' && item.hold_departure_seconds > 0)
  }
  assert.ok(held)
  const map = page.getByRole('region', { name: 'Автобусы на вашей линии' })
  await map.getByRole('button', { name: 'Ваш автобус · Автобус № 02' }).waitFor()
  await map.getByRole('button', { name: 'Автобус № 01', exact: true }).waitFor()
  await page.locator('.driver-command-detail').getByText('Улица 3-я · дополнительная пауза 60 с', { exact: true }).waitFor()
  await page.locator('.driver-departure').getByText(`${held.departure_seconds} с`, { exact: true }).waitFor()
  const mapBox = await map.locator('.live-map-wrap').boundingBox()
  assert.ok(mapBox.height > 400 && mapBox.y + 400 < 844)
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390)
  if (process.env.DISPATCHER_SCREENSHOTS) {
    await page.screenshot({ path: `${process.env.DISPATCHER_SCREENSHOTS}/driver-390-peers.png` })
  }

  const snapshotPattern = '**/api/v1/driver/snapshot'
  const cut = (route) => route.abort('failed')
  await page.route(snapshotPattern, cut)
  const disconnected = page.getByRole('alert').filter({ hasText: /Нет связи/ })
  await disconnected.getByText(/последний снимок [1-9]\d* с назад/).waitFor()
  const confirm = page.getByRole('button', { name: 'Подтвердить получение' })
  assert.ok(await confirm.isDisabled())
  await page.unroute(snapshotPattern, cut)
  await disconnected.waitFor({ state: 'hidden' })
  await confirm.click()
  await exact('Получение подтверждено').waitFor()
  await page.reload()
  await exact('Получение подтверждено').waitFor()
  await page.getByRole('button', { name: 'Выйти', exact: true }).click()
  await page.getByRole('heading', { name: 'Вход в систему' }).waitFor()
  await request(driver, '/driver/snapshot', 'GET', undefined, 401)

  const dispatchPage = await dispatcher.newPage()
  await dispatchPage.goto(`/driver?run_id=${run.id}&vehicle_id=bus-02`)
  await dispatchPage.getByRole('button', { name: 'Каталог прогонов' }).waitFor()
  assert.deepEqual(failures, [])
  console.log(`Chromium 390 px: назначение, другая роль и автобус, потеря связи, карта, подтверждение и выход проверены. Остаток ${held.departure_seconds} с.`)
} finally {
  await browser.close()
}
