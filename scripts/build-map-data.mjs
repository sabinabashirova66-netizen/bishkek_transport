import { mkdir, readFile, writeFile } from 'node:fs/promises'

const input = JSON.parse(await readFile('data/map/source/overpass-akzhar-corridor.json', 'utf8'))
const excludedFromRouting = new Set(['construction', 'footway', 'path', 'pedestrian', 'steps', 'track', 'service'])
const excludedFromBasemap = new Set(['construction', 'footway', 'path', 'pedestrian', 'steps', 'track'])
const ways = input.elements.filter((item) => item.type === 'way' && item.tags?.highway && item.geometry?.length > 1)
const nodes = new Map()
const graph = new Map()

const radians = (value) => value * Math.PI / 180
const distance = (a, b) => {
  const latitude = radians((a[1] + b[1]) / 2)
  return Math.hypot(radians(b[0] - a[0]) * Math.cos(latitude), radians(b[1] - a[1])) * 6371000
}

for (const way of ways.filter((item) => !excludedFromRouting.has(item.tags.highway))) {
  way.nodes.forEach((node, index) => nodes.set(node, [way.geometry[index].lon, way.geometry[index].lat]))
  for (let index = 1; index < way.nodes.length; index += 1) {
    const from = way.nodes[index - 1]
    const to = way.nodes[index]
    const weight = distance(nodes.get(from), nodes.get(to))
    const edge = { weight, wayId: way.id }
    if (way.tags.oneway !== '-1') graph.set(from, [...(graph.get(from) ?? []), { ...edge, node: to }])
    if (way.tags.oneway !== 'yes' && way.tags.oneway !== '1') graph.set(to, [...(graph.get(to) ?? []), { ...edge, node: from }])
  }
}

const nearestNode = (coordinate) => [...nodes.entries()].reduce((best, [node, point]) => {
  const metres = distance(coordinate, point)
  return metres < best.metres ? { node, metres } : best
}, { node: null, metres: Infinity })

function pathBetween(from, to) {
  const start = nearestNode(from)
  const finish = nearestNode(to)
  const queue = [{ node: start.node, metres: 0 }]
  const distances = new Map([[start.node, 0]])
  const previous = new Map()
  while (queue.length) {
    queue.sort((a, b) => a.metres - b.metres)
    const current = queue.shift()
    if (current.metres !== distances.get(current.node)) continue
    if (current.node === finish.node) break
    for (const edge of graph.get(current.node) ?? []) {
      const candidate = current.metres + edge.weight
      if (candidate >= (distances.get(edge.node) ?? Infinity)) continue
      distances.set(edge.node, candidate)
      previous.set(edge.node, { node: current.node, wayId: edge.wayId })
      queue.push({ node: edge.node, metres: candidate })
    }
  }
  if (!previous.has(finish.node) && finish.node !== start.node) throw new Error(`Нет дорожного пути между ${from} и ${to}`)
  const reversed = [finish.node]
  let cursor = finish.node
  while (cursor !== start.node) {
    cursor = previous.get(cursor).node
    reversed.push(cursor)
  }
  return reversed.reverse()
}

const anchors = [
  [74.6232712, 42.9580636], // Ак-Жар: выбранная учебная конечная на существующей улице
  [74.6117537, 42.8849646], // Абдрахманова × Жибек Жолу
  [74.6166105, 42.8850750], // Жибек Жолу × Ибраимова
  [74.6170530, 42.8756735], // Ибраимова × Чуй
  [74.6116586, 42.8757095], // Чуй × Абдрахманова
]

const routeNodes = anchors.slice(1).reduce((all, anchor, index) => {
  const leg = pathBetween(anchors[index], anchor)
  return [...all, ...(index ? leg.slice(1) : leg)]
}, [])
const routeCoordinates = routeNodes.map((node) => nodes.get(node))

const sourceNodes = new Map(input.elements.filter((item) => item.type === 'node').map((item) => [item.id, item]))
const stopSpecs = [
  ['stop-akzhar-terminal', 'Жилмассив «Ак-Жар»', null, [74.6232712, 42.9580636]],
  ['stop-akzhar-3rd-street', 'Улица 3-я', null, [74.6208969, 42.9538268]],
  ['stop-elebesova-north', 'Улица Элебесова', null, [74.6173523, 42.9488660]],
  ['stop-substation', 'Подстанция', 1702669164],
  ['stop-tb-hospital', 'Туберкулёзная больница', 1702669152],
  ['stop-equestrian-school', 'Конно-спортивная школа', null, [74.6123820, 42.9153327]],
  ['stop-vitebskaya', 'Улица Витебская', 1702665304],
  ['stop-fere', 'Улица Фере', null, [74.6125930, 42.9070366]],
  ['stop-shkolnaya', 'Школьная', 1702679135],
  ['stop-bchk', 'БЧК', 1746711242],
  ['stop-bayalinova', 'Улица Баялинова', 1702679138],
  ['stop-kurenkeeva', 'Улица Куренкеева', 1702679134],
  ['stop-abdrakhmanova-jibek', 'Улица Юсупа Абдрахманова', 644990510],
  ['stop-victory-square', 'Площадь Победы', null, [74.6170621, 42.8805174]],
  ['stop-tsum-aichurok', 'ЦУМ «Айчурёк»', 638341542],
]

const nearestRouteIndex = (coordinate) => routeCoordinates.reduce((best, point, index) => {
  const metres = distance(coordinate, point)
  return metres < best.metres ? { index, metres } : best
}, { index: -1, metres: Infinity })

const distanceToRoute = (coordinate) => routeCoordinates.slice(1).reduce((best, point, index) => {
  const start = routeCoordinates[index]
  const latitude = radians(coordinate[1])
  const scaleX = Math.cos(latitude)
  const segmentX = (point[0] - start[0]) * scaleX
  const segmentY = point[1] - start[1]
  const pointX = (coordinate[0] - start[0]) * scaleX
  const pointY = coordinate[1] - start[1]
  const lengthSquared = segmentX ** 2 + segmentY ** 2
  const ratio = Math.max(0, Math.min(1, lengthSquared ? (pointX * segmentX + pointY * segmentY) / lengthSquared : 0))
  const projected = [start[0] + (point[0] - start[0]) * ratio, start[1] + (point[1] - start[1]) * ratio]
  return Math.min(best, distance(coordinate, projected))
}, Infinity)

const stops = stopSpecs.map(([id, name, osmNode, fallback], index) => {
  const element = osmNode ? sourceNodes.get(osmNode) : null
  const coordinate = element ? [element.lon, element.lat] : fallback
  const projection = nearestRouteIndex(coordinate)
  return {
    type: 'Feature',
    id,
    properties: {
      id,
      name,
      sequence: index + 1,
      provenance: 'scenario',
      route31_status: 'unconfirmed',
      coordinate_source: element ? 'OpenStreetMap bus_stop/platform' : 'scenario point snapped to OSM road',
      osm_node_id: osmNode,
      route_offset_m: Math.round(distanceToRoute(coordinate)),
      route_vertex: projection.index,
    },
    geometry: { type: 'Point', coordinates: coordinate },
  }
})

for (let index = 1; index < stops.length; index += 1) {
  if (stops[index].properties.route_vertex <= stops[index - 1].properties.route_vertex) {
    throw new Error(`Нарушен порядок остановок: ${stops[index - 1].properties.id} → ${stops[index].properties.id}`)
  }
}

const routeFeature = {
  type: 'Feature',
  id: 'route-31-study-akzhar-ibraimova-outbound',
  properties: {
    id: 'route-31-study-akzhar-ibraimova-outbound',
    name: 'Учебный коридор Ак-Жар → ул. Ибраимова',
    direction_id: 'direction-akzhar-to-ibraimova',
    provenance: 'scenario',
    official_geometry_confirmed: false,
    source: 'OpenStreetMap road graph; community stop order checked against WikiRoutes',
  },
  geometry: { type: 'LineString', coordinates: routeCoordinates },
}

const corridorRoads = ways.filter((way) => {
  if (excludedFromBasemap.has(way.tags.highway)) return false
  const minDistance = way.geometry.reduce((best, point) => {
    const coordinate = [point.lon, point.lat]
    for (let index = 0; index < routeCoordinates.length; index += 4) best = Math.min(best, distance(coordinate, routeCoordinates[index]))
    return best
  }, Infinity)
  return minDistance <= 520
}).map((way) => ({
  type: 'Feature',
  id: `osm-way-${way.id}`,
  properties: {
    osm_id: way.id,
    name: way.tags.name ?? null,
    highway: way.tags.highway,
    oneway: way.tags.oneway === 'yes' || way.tags.oneway === '1',
    source: 'OpenStreetMap',
  },
  geometry: { type: 'LineString', coordinates: way.geometry.map((point) => [point.lon, point.lat]) },
}))

const metadata = {
  schema_version: '1.0.0',
  generated_at: '2026-12-05',
  bbox: [74.590, 42.865, 74.640, 42.970],
  source: 'OpenStreetMap contributors via Overpass API',
  source_url: 'https://overpass-api.de/api/interpreter',
  license: 'ODbL 1.0',
  attribution: '© OpenStreetMap contributors',
  route_status: 'Учебный коридор на реальных улицах; официальная геометрия маршрута № 31 не подтверждена',
  route_vertex_count: routeCoordinates.length,
  road_feature_count: corridorRoads.length,
  stop_count: stops.length,
}

const collections = {
  'streets.geojson': { type: 'FeatureCollection', metadata, features: corridorRoads },
  'route.geojson': { type: 'FeatureCollection', metadata, features: [routeFeature] },
  'stops.geojson': { type: 'FeatureCollection', metadata, features: stops },
}

const network = {
  version: 'b2-osm-2026-12-05',
  stops: stops.map((stop) => ({
    id: stop.properties.id,
    name: stop.properties.name,
    position: { longitude: stop.geometry.coordinates[0], latitude: stop.geometry.coordinates[1] },
    provenance: 'scenario',
  })),
  routes: [{
    id: routeFeature.properties.id,
    name: routeFeature.properties.name,
    direction_id: routeFeature.properties.direction_id,
    stop_sequence: stops.map((stop) => ({ stop_id: stop.properties.id, sequence: stop.properties.sequence })),
    geometry: routeFeature.geometry,
    provenance: 'scenario',
  }],
  road_segments: collections['streets.geojson'],
  approved_turnbacks: [],
  attribution: '© OpenStreetMap contributors · ODbL 1.0',
}

for (const directory of ['data/map', 'apps/web/public/data/map']) {
  await mkdir(directory, { recursive: true })
  for (const [filename, collection] of Object.entries(collections)) {
    await writeFile(`${directory}/${filename}`, `${JSON.stringify(collection)}\n`)
  }
  await writeFile(`${directory}/metadata.json`, `${JSON.stringify(metadata, null, 2)}\n`)
  await writeFile(`${directory}/network.json`, `${JSON.stringify(network)}\n`)
}

console.log(JSON.stringify(metadata, null, 2))
