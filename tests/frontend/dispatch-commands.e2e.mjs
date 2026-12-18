import { signIn, signInFromPage } from './workspace-login.mjs'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../../apps/web/package.json', import.meta.url))
const { chromium } = require('playwright')
const browser = await chromium.launch({
  executablePath: process.env.DRIVER_CHROMIUM || '/usr/bin/chromium',
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const baseURL = process.env.DISPATCHER_WEB_URL || 'http://127.0.0.1:5173'
const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 900 } })
const driverContext = await browser.newContext({ baseURL, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
const driver = await driverContext.newPage()
const external = []
for (const session of [context, driverContext]) {
  await session.route('**/*', (route) => {
    if (new URL(route.request().url()).origin === new URL(baseURL).origin) return route.continue()
    external.push(route.request().url())
    return route.abort('blockedbyclient')
  })
}
await signIn(context.request)
const dispatcher = await context.newPage()
const errors = []
context.on('page', (page) => page.on('pageerror', (error) => errors.push(error.message)))
dispatcher.on('pageerror', (error) => errors.push(error.message))
const button = (page, name) => page.getByRole('button', { name, exact: true })
const journal = dispatcher.getByRole('region', { name: 'История решений и исполнения' })
const commands = dispatcher.getByRole('region', { name: 'Команды водителю' })
const line = (name) => dispatcher.getByRole('article', { name, exact: true })

async function api(path, method = 'GET', data, status = 200) {
  const response = await context.request.fetch('/api/v1' + path, { method, data })
  const raw = await response.text()
  assert.equal(response.status(), status, raw)
  return raw ? JSON.parse(raw) : null
}

async function create(scenario) {
  await dispatcher.goto('/')
  await dispatcher.getByLabel('Сценарий', { exact: true }).selectOption(scenario)
  await button(dispatcher, 'Создать прогон').click()
  await dispatcher.waitForURL(/run_id=/)
  const id = new URL(dispatcher.url()).searchParams.get('run_id')
  await button(dispatcher, 'Запустить').click()
  await button(dispatcher, 'Пауза').click()
  await button(dispatcher, 'Продолжить').waitFor()
  return '/runs/' + id
}

async function step() {
  const advanced = dispatcher.waitForResponse((response) => response.url().endsWith('/advance') && response.ok())
  await button(dispatcher, 'Шаг +60 с').click()
  return (await advanced).json()
}

function row(name) {
  return journal.getByRole('listitem').filter({ hasText: name })
}

async function acknowledge(commandText) {
  const section = driver.locator('.driver-instruction')
  await section.getByText(commandText).waitFor()
  await section.getByText('Ожидает подтверждения', { exact: true }).waitFor()
  assert.equal(await driver.evaluate(() => document.documentElement.scrollWidth), 390)
  await button(section, 'Подтвердить получение').click()
  await section.getByText('Получение подтверждено', { exact: true }).waitFor()
}

try {
  const path = await create('dispatch-transfer')
  await step()
  assert.match(await line('31У').innerText(), /Машин на линии\s+3\s+Целевой интервал\s+4 мин/)
  assert.match(await line('32У').innerText(), /Машин на линии\s+2\s+Целевой интервал\s+8 мин/)
  await commands.getByLabel('Автобус', { exact: true }).selectOption('bus-02')
  assert.ok(await button(commands, 'Отправить перевод').isDisabled())
  await commands.getByText('Нет подходящего автобуса на рейсе исходной линии.').waitFor()
  await commands.getByLabel('Автобус', { exact: true }).selectOption('bus-01')

  await button(commands, 'Назначить прогон').click()
  await commands.getByText(/Прогон назначен водителю/).waitFor()
  await driver.goto('/driver')
  await signInFromPage(driver, 'driver-01', process.env.AKZHAR_DRIVER_01_PASSWORD || 'Akzhar-driver01-demo')
  await driver.getByText('Ближайшая остановка', { exact: true }).waitFor()
  const driverMap = driver.getByRole('region', { name: 'Автобусы на вашей линии' })
  const ownMarker = driverMap.getByRole('button', { name: 'Ваш автобус · Автобус № 01' })
  await ownMarker.waitFor()
  assert.equal(await driverMap.locator('[data-vehicle-id^="bus-32-"]').count(), 0)
  await dispatcher.getByText('Процент на автобусе — доля занятых мест', { exact: true }).waitFor()
  const holdRequest = dispatcher.waitForResponse((response) => response.url().endsWith('/driver-commands') && response.status() === 201)
  await button(commands, 'Удержать на 60 с').click()
  const hold = await (await holdRequest).json()
  const holdRow = row('Задержать автобус на остановке')
  await holdRow.getByText('Получение · Ожидает подтверждения').waitFor()
  await driver.getByText('Улица 3-я · дополнительная пауза 60 с', { exact: true }).waitFor()
  await driverMap.getByText('Ожидание', { exact: true }).waitFor()
  await acknowledge('Улица 3-я · дополнительная пауза 60 с')
  await holdRow.getByText(/Получение · Подтверждено/).waitFor()
  await holdRow.getByText('Исполнение · Ожидает исполнения').waitFor()
  const dwelling = await step()
  assert.equal(dwelling.driver_commands.find(({ id }) => id === hold.id).execution_status, 'pending')
  const heldBus = dwelling.vehicles.find(({ vehicle_id }) => vehicle_id === 'bus-01')
  assert.equal(heldBus.stopped_at_id, 'stop-akzhar-3rd-street')
  assert.ok(heldBus.hold_departure_seconds > 0)
  await driver.locator('.driver-departure').getByText(`${heldBus.hold_departure_seconds} с`, { exact: true }).waitFor()
  if (process.env.DISPATCHER_SCREENSHOTS) {
    for (const [page, name] of [[dispatcher, 'dispatcher-1440'], [driver, 'driver-390']]) {
      await page.evaluate(() => window.scrollTo(0, 0))
      await page.screenshot({ path: `${process.env.DISPATCHER_SCREENSHOTS}/${name}-hold.png`, animations: 'disabled' })
    }
  }
  await step()
  await holdRow.getByText('Исполнение · Исполнено', { exact: true }).waitFor()
  await driver.getByText('Команда диспетчера', { exact: true }).waitFor({ state: 'hidden' })

  const transferRequest = dispatcher.waitForResponse((response) => response.url().endsWith('/driver-commands') && response.status() === 201)
  await button(commands, 'Отправить перевод').dblclick()
  const transferResponse = await transferRequest
  const transfer = await transferResponse.json()
  const body = transferResponse.request().postDataJSON()
  const transferRow = row('Перевести автобус на другую линию')
  await transferRow.getByText('Исполнение · Ожидает исполнения').waitFor()
  await acknowledge(/Улица Витебская · переход на 32У/)
  await transferRow.getByText(/Получение · Подтверждено/).waitFor()
  assert.equal((await api(path + '/driver-commands', 'POST', body, 201)).id, transfer.id)
  const receiptPath = `${path}/driver-commands/${transfer.id}/receipt/bus-01`
  assert.equal((await driver.request.put('/api/v1' + receiptPath)).status(), 200)
  assert.equal((await context.request.put('/api/v1' + receiptPath)).status(), 403)
  const before = await api(path + '/snapshot')
  assert.deepEqual(before.lines.map((item) => item.active_vehicle_count), [3, 2])

  await Promise.all([dispatcher.reload(), driver.reload()])
  await transferRow.getByText(/Получение · Подтверждено/).waitFor()
  await transferRow.getByText('Исполнение · Ожидает исполнения').waitFor()
  await driver.locator('.driver-instruction').filter({ hasText: 'переход на 32У' })
    .getByText('Получение подтверждено').waitFor()

  let after = before
  for (let i = 0; i < 10 && after.driver_commands.find(({ id }) => id === transfer.id).execution_status === 'pending'; i++) {
    after = await step()
  }
  await transferRow.getByText('Исполнение · Исполнено', { exact: true }).waitFor()
  assert.deepEqual(after.lines.map((item) => item.active_vehicle_count), [2, 3])
  assert.deepEqual(after.lines.map((item) => item.target_headway_seconds), [360, 320])
  assert.equal(after.lines[0].measured_headway_seconds, null)
  assert.ok(after.lines[1].measured_headway_seconds === null || after.lines[1].measured_headway_seconds === 10)
  assert.equal(after.vehicles.find(({ vehicle_id }) => vehicle_id === 'bus-01').route_id, 'route-32u-training')
  const { items } = await api(path + '/events?limit=500')
  const transferEvents = items.filter(({ payload }) => payload.decision_id === transfer.id)
  assert.deepEqual(transferEvents.map(({ kind }) => kind), ['DECISION_RECORDED', 'DRIVER_COMMAND_ACKNOWLEDGED', 'DECISION_EXECUTION'])
  const applied = transferEvents.at(-1)
  assert.equal(applied.payload.stop_id, 'stop-vitebskaya')
  assert.ok(applied.occurred_at > transferEvents[1].occurred_at)
  assert.ok(after.measurements.some((item) => item.vehicle_id === 'bus-01' && item.trip_id === body.trip_id
    && item.stop_id === applied.payload.stop_id))
  assert.ok(after.measurements.some((item) => item.vehicle_id === 'bus-01' && item.trip_id !== body.trip_id
    && item.stop_id === applied.payload.stop_id && item.arrival_at === applied.occurred_at))

  await Promise.all([dispatcher.reload(), driver.reload()])
  await transferRow.getByText('Исполнение · Исполнено', { exact: true }).waitFor()
  await transferRow.getByText(/Получение · Подтверждено/).waitFor()
  await driver.getByText('История команд', { exact: true }).click()
  const driverTransfer = driver.locator('.driver-history article').filter({ hasText: 'переход на 32У' })
  await driverTransfer.getByText('Получение подтверждено').waitFor()
  await driverTransfer.getByText('Исполнение · Исполнено', { exact: true }).waitFor()
  await driver.locator('.driver-brief-meta').getByText('32У', { exact: true }).waitFor()
  await ownMarker.waitFor()
  await driverMap.getByRole('button', { name: 'Автобус № 3201', exact: true }).waitFor()
  assert.equal(await driverMap.locator('[data-vehicle-id="bus-02"]').count(), 0)
  assert.match(await line('31У').innerText(), /Машин на линии\s+2\s+Целевой интервал\s+6 мин/)
  assert.match(await line('32У').innerText(), /Машин на линии\s+3\s+Целевой интервал\s+5,3 мин/)

  let measured = after
  for (let i = 0; i < 15 && measured.lines.some((item) => item.measured_headway_seconds === null); i++) {
    measured = await step()
  }
  assert.ok(measured.lines.every((item) => item.measured_headway_seconds > 0))
  const otherBus = measured.vehicles.find(({ vehicle_id }) => vehicle_id === 'bus-02')
  assert.match(measured.command_availability.find(({ vehicle_id }) => vehicle_id === otherBus.vehicle_id).transfer_reason, /не менее 2/)

  const unavailablePath = await create('dispatch-no-transfer-point')
  const unavailable = await step()
  await commands.getByLabel('Автобус', { exact: true }).selectOption('bus-01')
  await commands.getByText('В сценарии нет согласованной точки перехода.').waitFor()
  assert.ok(await button(commands, 'Отправить перевод').isDisabled())
  const unavailableBus = unavailable.vehicles.find(({ vehicle_id }) => vehicle_id === 'bus-01')
  await api(unavailablePath + '/driver-commands', 'POST', { ...body, trip_id: unavailableBus.trip_id }, 409)
  await journal.getByText('В журнале пока нет решений.').waitFor()
  assert.deepEqual(unavailable.lines.map((item) => item.active_vehicle_count), [3, 2])
  assert.deepEqual(external, [])
  assert.deepEqual(errors, [])
  console.log(JSON.stringify({
    run: path, holdDepartureSeconds: heldBus.hold_departure_seconds,
    transferAt: applied.occurred_at, fleets: [before.lines, after.lines], unavailableRun: unavailablePath,
  }))
  console.log('Chromium: удержание, перевод, повторные запросы, недоступный перевод и перезагрузка обеих вкладок проверены.')
} finally {
  await browser.close()
}
