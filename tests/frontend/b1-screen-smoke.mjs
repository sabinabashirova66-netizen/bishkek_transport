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
