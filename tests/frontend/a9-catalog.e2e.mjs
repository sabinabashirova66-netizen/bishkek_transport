import { signIn } from './workspace-login.mjs'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../../apps/web/package.json', import.meta.url))
const { chromium } = require('playwright')
const baseURL = process.env.A9_WEB_URL ?? 'http://127.0.0.1:5173'
assert.ok(process.argv[2], 'Pass the capture file from scripts.a9_smoke --save')
const [{ group }] = JSON.parse(await readFile(process.argv[2], 'utf8'))
assert.ok(group?.comparison)
const run = group.runs.find((item) => item.policy === 'HEADWAY')
const groupPath = `/api/v1/experiment-groups/${group.id}`
const exportPath = groupPath + '/export'
const exportRoute = `**${exportPath}`
const catalogPath = /\/api\/v1\/runs\?/
const browser = await chromium.launch({
  executablePath: process.env.A9_CHROMIUM || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})

try {
  const page = await browser.newPage({ baseURL, acceptDownloads: true })
  await signIn(page.request)
  await page.goto('/')
  const catalogTab = page.getByRole('button', { name: 'Каталог прогонов', exact: true })
  const catalog = page.getByRole('region', { name: 'Каталог прогонов', exact: true })
  const codes = catalog.locator('tbody code')
  const row = catalog.getByRole('row').filter({ hasText: run.run_id })

  async function readPage(action, filters = {}) {
    const [response] = await Promise.all([
      page.waitForResponse((item) => catalogPath.test(item.url()) && item.request().method() === 'GET'),
      action(),
    ])
    assert.ok(response.ok(), await response.text())
    const { searchParams } = new URL(response.url())
    for (const key of ['scenario_id', 'status', 'run_mode', 'after']) {
      assert.equal(searchParams.get(key), filters[key] ?? null, key)
    }
    const data = await response.json()
    if (data.items.length) {
      await codes.last().waitFor()
      assert.deepEqual(await codes.allTextContents(), data.items.map((item) => item.id))
    }
    return data
  }

  const fail = (route) => route.abort('failed')
  await page.route(catalogPath, fail)
  await catalogTab.click()
  await catalog.getByRole('alert').filter({ hasText: 'Не удалось загрузить каталог' }).waitFor()
  await page.unroute(catalogPath, fail)
  const first = await readPage(() => catalog.getByRole('button', { name: 'Повторить загрузку каталога' }).click())
  assert.ok(first.next_after, 'Seed more than one catalog page using A8/A9 before the browser check')
  const second = await readPage(() => catalog.getByRole('button', { name: 'Далее' }).click(), { after: first.next_after })
  await catalog.getByText('Страница 2', { exact: true }).waitFor()
  assert.ok(second.items.length)
  const firstIds = new Set(first.items.map((item) => item.id))
  assert.ok(second.items.every((item) => !firstIds.has(item.id)))
  await readPage(() => catalog.getByRole('button', { name: 'Назад' }).click())
  await readPage(() => catalog.getByRole('button', { name: 'Далее' }).click(), { after: first.next_after })

  const scenario_id = group.inputs.scenario_id
  await readPage(() => catalog.getByLabel('Сценарий', { exact: true }).selectOption(scenario_id), { scenario_id })
  await readPage(() => catalog.getByLabel('Режим', { exact: true }).selectOption('automatic'),
    { scenario_id, run_mode: 'automatic' })
  const filters = { scenario_id, run_mode: 'automatic' }
  const empty = await readPage(() => catalog.getByLabel('Статус', { exact: true }).selectOption('failed'),
    { ...filters, status: 'failed' })
  assert.equal(empty.items.length, 0)
  await catalog.getByText('По выбранным фильтрам прогонов нет.').waitFor()
  const completed = { ...filters, status: 'completed' }
  const filtered = await readPage(() => catalog.getByLabel('Статус', { exact: true }).selectOption('completed'), completed)
  assert.ok(filtered.items.every((item) => Object.entries(completed).every(([key, value]) => item[key] === value)))

  await row.getByRole('button', { name: 'Открыть прогон' }).click()
  assert.equal(new URL(page.url()).searchParams.get('run_id'), run.run_id)
  await page.locator('.saved-run-settings').waitFor()
  await page.getByRole('button', { name: 'Анализ', exact: true }).click()
  await page.getByText(`Прогон · ${run.run_id}`, { exact: true }).waitFor()

  await readPage(() => catalogTab.click())
  await readPage(() => catalog.getByLabel('Сценарий', { exact: true }).selectOption(scenario_id), { scenario_id })
  await readPage(() => catalog.getByLabel('Режим', { exact: true }).selectOption('automatic'), filters)
  await row.getByRole('button', { name: 'Открыть группу' }).click()
  assert.equal(new URL(page.url()).searchParams.get('group_id'), group.id)
  const experiment = page.getByRole('region', { name: 'Эксперимент политик' })
  const table = experiment.getByRole('table', { name: 'Итоговые показатели сервера' })
  await table.waitFor()
  const metric = group.comparison.runs.find((item) => item.run_id === run.run_id).mean_wait_minutes
  const formatted = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(metric)
  assert.equal(await table.getByRole('row').filter({ hasText: 'Среднее ожидание, мин' }).getByRole('cell').nth(1).textContent(), formatted)
  const journal = experiment.locator('details').filter({ hasText: 'Журнал действий · HEADWAY' })
  await journal.getByRole('listitem').first().waitFor()

  const downloadButton = experiment.getByRole('button', { name: 'Скачать сравнение JSON' })
  await page.route(exportRoute, fail)
  await downloadButton.click()
  await experiment.getByText(/Не удалось скачать сравнение/).waitFor()
  await page.unroute(exportRoute, fail)
  const [response, download] = await Promise.all([
    page.waitForResponse((item) => new URL(item.url()).pathname === exportPath),
    page.waitForEvent('download'),
    downloadButton.click(),
  ])
  assert.equal(response.status(), 200)
  assert.equal(download.suggestedFilename(), `comparison-${group.comparison.id}.json`)
  const bytes = await readFile(await download.path())
  const apiExport = await page.request.get(exportPath)
  assert.equal(apiExport.status(), 200)
  assert.ok(bytes.equals(await apiExport.body()), 'Downloaded file differs from the export endpoint')
  assert.deepEqual(JSON.parse(bytes), group.comparison)

  const unfinished = { ...group, status: 'running', comparison: null, runs: group.runs.map((item) => ({
    ...item, status: 'running', simulation_seconds: 60,
  })) }
  await page.route(`**${groupPath}`, (route) => route.fulfill({ json: unfinished }))
  await page.reload()
  await experiment.getByText('Сравнение и JSON будут доступны после завершения всех прогонов группы.').waitFor()
  assert.equal(await downloadButton.count(), 0)
  await experiment.getByRole('button', { name: 'Продолжить эксперимент' }).waitFor()
  await page.route(catalogPath, (route) => route.fulfill({ json: { items: [], next_after: null } }))
  await catalogTab.click()
  await catalog.getByText('В каталоге пока нет прогонов.').waitFor()
  console.log('A9 browser: catalog, filters, cursors, restored run and group, journal, metrics and exact export bytes')
} finally {
  await browser.close()
}
