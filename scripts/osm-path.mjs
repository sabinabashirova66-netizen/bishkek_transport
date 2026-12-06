import { readFile } from 'node:fs/promises'

const data = JSON.parse(await readFile('data/map/source/overpass-akzhar-corridor.json', 'utf8'))
const excluded = new Set(['construction', 'footway', 'path', 'pedestrian', 'steps', 'track', 'service'])
const coordinates = new Map()
const graph = new Map()

const radians = (value) => value * Math.PI / 180
const distance = (a, b) => {
  const lat = radians((a[1] + b[1]) / 2)
  const x = radians(b[0] - a[0]) * Math.cos(lat)
  const y = radians(b[1] - a[1])
  return Math.hypot(x, y) * 6371000
}

for (const way of data.elements.filter((item) => item.type === 'way' && item.tags?.highway && !excluded.has(item.tags.highway))) {
  way.nodes.forEach((node, index) => coordinates.set(node, [way.geometry[index].lon, way.geometry[index].lat]))
  for (let index = 1; index < way.nodes.length; index += 1) {
    const a = way.nodes[index - 1]
    const b = way.nodes[index]
    const weight = distance(coordinates.get(a), coordinates.get(b))
    const oneway = way.tags.oneway
    if (oneway !== '-1') graph.set(a, [...(graph.get(a) ?? []), { node: b, weight, way }])
    if (oneway !== 'yes' && oneway !== '1') graph.set(b, [...(graph.get(b) ?? []), { node: a, weight, way }])
  }
}

const nearest = ([lon, lat]) => [...coordinates.entries()].reduce((best, item) => {
  const candidate = distance([lon, lat], item[1])
  return candidate < best.distance ? { node: item[0], distance: candidate } : best
}, { node: null, distance: Infinity })

const start = nearest([Number(process.argv[2]), Number(process.argv[3])])
const finish = nearest([Number(process.argv[4]), Number(process.argv[5])])
const queue = [{ node: start.node, distance: 0 }]
const distances = new Map([[start.node, 0]])
const previous = new Map()

while (queue.length) {
  queue.sort((a, b) => a.distance - b.distance)
  const current = queue.shift()
  if (current.distance !== distances.get(current.node)) continue
  if (current.node === finish.node) break
  for (const edge of graph.get(current.node) ?? []) {
    const candidate = current.distance + edge.weight
    if (candidate >= (distances.get(edge.node) ?? Infinity)) continue
    distances.set(edge.node, candidate)
    previous.set(edge.node, { node: current.node, way: edge.way })
    queue.push({ node: edge.node, distance: candidate })
  }
}

const steps = []
let cursor = finish.node
while (cursor !== start.node && previous.has(cursor)) {
  const entry = previous.get(cursor)
  steps.push({ node: cursor, way: entry.way.id, name: entry.way.tags.name ?? 'без названия', highway: entry.way.tags.highway })
  cursor = entry.node
}
steps.reverse()
const ways = steps.filter((step, index) => index === 0 || step.way !== steps[index - 1].way)
console.log(JSON.stringify({ start, finish, distance_m: distances.get(finish.node) ?? null, reached: cursor === start.node, ways }, null, 2))
