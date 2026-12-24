import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { signIn } from './workspace-login.mjs'

const require = createRequire(new URL('../../apps/web/package.json', import.meta.url))
const { chromium } = require('playwright')
const baseURL = process.env.DISPATCHER_WEB_URL || 'http://127.0.0.1:5173'
const scenario = process.env.SMART_TRANSFER_SCENARIO
assert.ok(scenario, 'Укажите SMART_TRANSFER_SCENARIO с доступным авто-TRANSFER для seed 42.')

const browser = await chromium.launch({
  executablePath: process.env.DRIVER_CHROMIUM || '/usr/bin/chromium',
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
try {
  const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 900 } })
  const driverContext = await browser.newContext({ baseURL, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  for (const session of [context, driverContext]) {
    await session.route('**/*', (route) => new URL(route.request().url()).origin === new URL(baseURL).origin
      ? route.continue() : route.abort('blockedbyclient'))
  }
  await signIn(context.request)
  const dispatcher = await context.newPage()
  const driver = await driverContext.newPage()
  const button = (target, name) => target.getByRole('button', { name, exact: true })
  const journal = dispatcher.getByRole('region', { name: 'История решений и исполнения' })
  const instructions = driver.locator('.driver-instruction')

  async function api(path, method = 'GET', data, status = 200) {
    const response = await context.request.fetch('/api/v1' + path, { method, data })
    const body = await response.text()
    assert.equal(response.status(), status, body)
    return body ? JSON.parse(body) : null
  }

  async function openRecommendation() {
    const run = await api('/runs', 'POST', { scenario_id: scenario, seed: 42, policy: 'FIXED' }, 201)
    const path = '/runs/' + run.id
    await api(path + '/control', 'POST', { action: 'run' })
    await api(path + '/control', 'POST', { action: 'pause' })
    for (let elapsed = 0; elapsed < 3600; elapsed += 60) {
      const snapshot = await api(path + '/advance', 'POST', { simulation_seconds: 60 })
      const { items } = await api(path + '/recommendations')
      const option = items.find(({ kind, status }) => kind === 'TRANSFER' && status === 'available')
      if (!option) continue
      assert.equal(snapshot.lines.length, 2)
      assert.ok(snapshot.lines.every((line) => Number.isFinite(line.priority_score)))
      assert.ok(option.forecast.source_headway_minutes.value > 0)
      assert.ok(option.forecast.destination_headway_minutes.value > 0)
      await dispatcher.goto('/?run_id=' + run.id)
      const card = dispatcher.locator(`[data-recommendation-id="${option.id}"]`)
      await card.waitFor()
      await card.getByText('Прогноз и ограничения', { exact: true }).click()
      await card.getByText('Интервал исходной линии', { exact: true }).waitFor()
      await card.getByText('Интервал принимающей линии', { exact: true }).waitFor()
      await dispatcher.getByText('Приоритет', { exact: true }).first().waitFor()
      return { path, card, id: run.id }
    }
    throw new Error(`Для ${scenario} не появилось доступной рекомендации TRANSFER.`)
  }

  async function decide(card, action) {
    await button(card, action).click()
    const response = dispatcher.waitForResponse((item) => item.url().endsWith('/decisions') && item.status() === 201)
    await button(dispatcher.getByRole('dialog'), 'Подтвердить').click()
    return (await response).json()
  }

  async function acknowledge(heading) {
    await instructions.getByRole('heading', { name: heading }).waitFor()
    await button(instructions, 'Подтвердить получение').click()
    await instructions.getByText('Получение подтверждено', { exact: true }).waitFor()
  }

  async function finishCommand(path, decisionId, vehicleId, routeId) {
    for (let elapsed = 0; elapsed < 1800; elapsed += 60) {
      const snapshot = await api(path + '/advance', 'POST', { simulation_seconds: 60 })
      const item = snapshot.driver_commands.find(({ id }) => id === decisionId)
      assert.ok(item?.acknowledged_at)
      assert.notEqual(item.execution_status, 'failed')
      if (item.execution_status === 'applied') {
        const vehicle = snapshot.vehicles.find(({ vehicle_id }) => vehicle_id === vehicleId)
        assert.equal(vehicle.route_id, routeId)
        return vehicle
      }
    }
    throw new Error(`Команда ${decisionId} не была исполнена в пределах 30 минут сценария.`)
  }

  const rejected = await openRecommendation()
  const rejection = await decide(rejected.card, 'Отклонить')
  assert.equal(rejection.choice, 'reject')
  assert.equal(rejection.execution_status, 'not_applicable')
  await journal.getByText('Отклонено', { exact: false }).waitFor()

  const accepted = await openRecommendation()
  const decision = await decide(accepted.card, 'Принять')
  assert.equal(decision.execution_status, 'pending')
  const snapshot = await api(accepted.path + '/snapshot')
  const command = snapshot.driver_commands.find(({ id }) => id === decision.id)
  assert.equal(command?.kind, 'TRANSFER')
  await api('/driver-assignments/' + command.vehicle_id, 'PUT', { run_id: accepted.id }, 204)
  const number = command.vehicle_id.slice(-2)
  await signIn(driverContext.request, 'driver-' + number,
    process.env[`AKZHAR_DRIVER_${number}_PASSWORD`] || `Akzhar-driver${number}-demo`)
  await driver.goto('/')
  await acknowledge('Перевод на другую линию')
  const moved = await finishCommand(accepted.path, decision.id, command.vehicle_id, command.destination_route_id)
  assert.equal(moved.origin_route_id, command.source_route_id)

  const commands = dispatcher.getByRole('region', { name: 'Команды водителю' })
  await commands.getByLabel('Автобус').selectOption(command.vehicle_id)
  const returnButton = button(commands, 'Вернуть на исходную линию')
  await returnButton.waitFor()
  if (process.env.SMART_TRANSFER_FORWARD_ONLY === '1') {
    assert.ok(await returnButton.isDisabled())
    await commands.getByText('Сценарий пока не поддерживает возврат на точке перехода.', { exact: true }).waitFor()
    console.log('Проверены приоритет, прогноз, отклонение, принятие, исполнение и подтверждение TRANSFER.')
  } else {
    const response = dispatcher.waitForResponse((item) => item.url().endsWith('/driver-commands') && item.status() === 201)
    await returnButton.click()
    const returning = await (await response).json()
    const afterSend = await api(accepted.path + '/snapshot')
    const returnCommand = afterSend.driver_commands.find(({ id }) => id === returning.id)
    assert.equal(returnCommand?.kind, 'RETURN_TRANSFER')
    await acknowledge(/Возврат на исходную линию/)
    const returned = await finishCommand(accepted.path, returning.id, command.vehicle_id, command.source_route_id)
    assert.equal(returned.origin_route_id ?? null, null)
    console.log('Проверены авто-TRANSFER, ручной возврат и подтверждение обеих команд водителем.')
  }
} finally {
  await browser.close()
}
