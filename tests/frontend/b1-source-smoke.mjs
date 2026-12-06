import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

const app = await readFile(new URL('../../apps/web/src/App.tsx', import.meta.url), 'utf8')
const client = await readFile(new URL('../../apps/web/src/api/client.ts', import.meta.url), 'utf8')
const dataSource = await readFile(new URL('../../apps/web/src/data/dashboard.ts', import.meta.url), 'utf8')

for (const label of ['Диспетчер', 'Анализ', 'Сравнение', 'Загружаем рабочее пространство', 'Данных пока нет', 'Не удалось загрузить данные', 'Соединение потеряно']) {
  assert.ok(app.includes(label), `Отсутствует обязательное состояние или раздел: ${label}`)
}
for (const path of ['/health', '/network', '/scenarios', '/runs', '/advance', '/control', '/snapshot', '/stream', '/recommendations', '/decisions', '/events', '/metrics', '/comparisons']) {
  assert.ok(client.includes(path), `Типизированный клиент не покрывает путь: ${path}`)
}
assert.match(dataSource, /import\.meta\.env\.DEV/, 'Fixture должен быть ограничен средой разработки')
assert.match(dataSource, /new ApiClient/, 'Рабочий источник должен использовать реальный API-клиент')
console.log('Исходный smoke: разделы, состояния и пути OpenAPI присутствуют.')
