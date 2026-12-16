import assert from 'node:assert/strict'
import { readFile, readdir } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
const dist = new URL('../../apps/web/dist/', import.meta.url)
const html = await readFile(new URL('index.html', dist), 'utf8')
assert.match(html, /<div id="root"><\/div>/, 'В сборке отсутствует корневой элемент React')
const scripts = (await readdir(new URL('assets/', dist))).filter((name) => name.endsWith('.js'))
assert.ok(scripts.length > 0, 'В сборке отсутствует JavaScript экрана')
const assetsPath = fileURLToPath(new URL('assets/', dist))
const bundle = (await Promise.all(scripts.map((name) => readFile(join(assetsPath, name), 'utf8')))).join('\n')
for (const label of ['Диспетчерская · Ак-Жар', 'Диспетчер', 'Анализ', 'Сравнение', 'Соединение потеряно']) assert.ok(bundle.includes(label), `В экранной сборке отсутствует русский текст: ${label}`)
assert.ok(!bundle.includes('Учебное утро · каркас'), 'Рабочая сборка не должна содержать данные fixture-адаптера')
console.log('Экранный smoke: production-страница и русские состояния присутствуют, fixture не включён в рабочий bundle.')
for (const marker of ['b3-demo-snapshot', 'b3-demo-bus-', 'Учебный рейс', 'Б-31-04', 'Учебная загрузка', '0.34,0.39,0.48']) {
  assert.ok(!bundle.includes(marker), `В рабочую сборку попала демонстрационная телеметрия: ${marker}`)
}
for (const label of ['Входы и выходы', 'Загрузка по участкам', 'Интервалы во времени', 'места закончились; точное число ожидающих неизвестно']) {
  assert.ok(bundle.includes(label), `В рабочей сборке отсутствует экран анализа: ${label}`)
}
for (const marker of ['b4-demo-decisions', 'b4-demo-decision-', 'b4-fixture-v1']) {
  assert.ok(!bundle.includes(marker), `В рабочую сборку попали учебные ответы B4: ${marker}`)
}
for (const label of ['Решения диспетчера', 'Доказательства', 'История решений и исполнения', 'Подтвердить']) {
  assert.ok(bundle.includes(label), `В рабочей сборке отсутствует элемент панели решений: ${label}`)
}

for (const endpoint of ['/scenarios', '/runs', '/control', '/advance', '/snapshot', '/stream', '/recommendations', '/decisions', '/events?', '/comparisons', '/experiment-groups', '/resume', 'Idempotency-Key', 'group_id']) {
  assert.ok(bundle.includes(endpoint), `В рабочей сборке отсутствует API-маршрут: ${endpoint}`)
}
for (const label of ['Создать прогон', 'Сравнение решений диспетчера', 'Эксперимент политик', 'Затраты, автобусо-ч']) {
  assert.ok(bundle.includes(label), `В рабочей сборке отсутствует элемент управления B5: ${label}`)
}
