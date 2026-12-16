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
    const errors = []
    const apiDecisions = []
    page.on('pageerror', (error) => errors.push(error.message))
    page.on('request', (request) => {
      if (request.method() === 'POST' && request.url().endsWith('/decisions')) apiDecisions.push(request)
    })
    await page.goto('/')
    await page.getByRole('heading', { name: 'На какой линии нужна помощь?' }).waitFor()
    const overview = page.locator('.line-overview')
    assert.equal(await overview.locator('.line-card').count(), 2)
    for (const card of await overview.locator('.line-card').all()) {
      assert.deepEqual(await card.locator('dt').allTextContents(), ['Интервал', 'Загрузка', 'На линии', 'Доступный резерв'])
    }
    await page.getByRole('button', { name: /31У Ак-Жар/ }).click()
    await page.getByText('Линия работает стабильно. Вмешательство не требуется.').waitFor()
    await page.getByRole('button', { name: /Дефицит вместимости/ }).click()
    assert.match(await page.locator('.line-cause').innerText(), /Витебская → Улица Фере[\s\S]+Б-32-03[\s\S]+11 пассажиров/)
    const reserve = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Выпустить резерв' }) })
    const transfer = page.getByRole('article').filter({ has: page.getByRole('heading', { name: 'Перевести автобус на другую линию' }) })
    await transfer.getByText('Прогноз при переводе · следующие 30 мин').waitFor()
    assert.match(await transfer.innerText(), /Б-31-05[\s\S]+31У Ак-Жар — БЧК → 32У Дордой — Фере[\s\S]+Улица Витебская/)
    assert.match(await transfer.innerText(), /машин 5 → 4[\s\S]+машин 3 → 4[\s\S]+при минимуме 5/)
    assert.equal(await transfer.getByRole('button', { name: 'Перевести автобус' }).isDisabled(), true)
    await page.locator('.live-map canvas').waitFor()
    await page.locator('.map-loading').waitFor({ state: 'hidden' })
    if (process.env.DISPATCHER_SCREENSHOTS) {
      await page.evaluate(() => window.scrollTo(0, 0))
      await page.screenshot({ path: `${process.env.DISPATCHER_SCREENSHOTS}/dispatcher-${width}.png`, fullPage: true })
    }
    await page.getByRole('button', { name: /Точка перехода · Улица Витебская/ }).click()
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-labelledby') === 'transfer-title')
    await page.getByRole('button', { name: /Автобус Б-32-03, дефицит вместимости/ }).click()
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-labelledby') === 'actions-title')
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width)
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
  process.stdout.write('Диспетчерская: демо на 1440 и 390 px, ограничения перевода и выпуск резерва через API проверены.\n')
} finally {
  await browser.close()
}
