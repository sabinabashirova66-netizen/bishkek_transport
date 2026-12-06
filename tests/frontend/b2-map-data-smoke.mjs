import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

const root = new URL('../../', import.meta.url)
const readJson = async (path) => JSON.parse(await readFile(new URL(path, root), 'utf8'))
const [source, streets, route, stops, network] = await Promise.all([
  readJson('data/map/source/overpass-akzhar-corridor.json'),
  readJson('data/map/streets.geojson'),
  readJson('data/map/route.geojson'),
  readJson('data/map/stops.geojson'),
  readJson('data/map/network.json'),
])

const key = (point) => `${Number(point[0]).toFixed(7)},${Number(point[1]).toFixed(7)}`
const directedEdges = new Set()
for (const way of source.elements.filter((item) => item.type === 'way' && item.tags?.highway && item.geometry?.length > 1)) {
  for (let index = 1; index < way.geometry.length; index += 1) {
    const from = [way.geometry[index - 1].lon, way.geometry[index - 1].lat]
    const to = [way.geometry[index].lon, way.geometry[index].lat]
    if (way.tags.oneway !== '-1') directedEdges.add(`${key(from)}>${key(to)}`)
    if (way.tags.oneway !== 'yes' && way.tags.oneway !== '1') directedEdges.add(`${key(to)}>${key(from)}`)
  }
}

assert.equal(streets.type, 'FeatureCollection')
assert.equal(route.features.length, 1)
assert.equal(stops.features.length, 15)
assert.equal(network.routes[0].id, 'route-31-study-akzhar-ibraimova-outbound')
assert.equal(network.attribution, '© OpenStreetMap contributors · ODbL 1.0')
assert.ok(streets.features.length > 100 && streets.features.length < 1500, 'Extract должен быть ограниченным, но достаточным для подложки')

const coordinates = route.features[0].geometry.coordinates
const segmentLength = (a, b) => Math.hypot((b[0] - a[0]) * 80000, (b[1] - a[1]) * 111000)
for (let index = 1; index < coordinates.length; index += 1) {
  assert.ok(directedEdges.has(`${key(coordinates[index - 1])}>${key(coordinates[index])}`), `Прыжок или движение против oneway у вершины ${index}`)
  assert.ok(segmentLength(coordinates[index - 1], coordinates[index]) < 300, `Слишком длинный скачок у вершины ${index}`)
}

let previousVertex = -1
for (const [index, stop] of stops.features.entries()) {
  assert.equal(stop.properties.sequence, index + 1)
  assert.match(stop.properties.id, /^stop-[a-z0-9-]+$/)
  assert.equal(stop.properties.provenance, 'scenario')
  assert.equal(stop.properties.route31_status, 'unconfirmed')
  assert.ok(stop.properties.route_vertex > previousVertex, `Нарушен порядок у ${stop.properties.id}`)
  previousVertex = stop.properties.route_vertex
}

const sourceText = await readFile(new URL('apps/web/src/components/LiveMap.tsx', root), 'utf8')
assert.ok(!sourceText.includes('tile.openstreetmap.org'), 'Нельзя подключать стандартные OSM-тайлы')
assert.match(sourceText, /href="https:\/\/www\.openstreetmap\.org\/copyright"[^>]*>© Участники OpenStreetMap · ODbL/)
assert.match(sourceText, /pointAlong\(path/)
console.log('B2 map smoke: GeoJSON-схема, направление, непрерывность, ID и офлайн-источники проверены.')
