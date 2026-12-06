import { mkdir, writeFile } from 'node:fs/promises'

const query = `[out:json][timeout:90];
(
  way["highway"](42.865,74.590,42.970,74.640);
  node["highway"="bus_stop"](42.865,74.590,42.970,74.640);
  node["public_transport"="platform"](42.865,74.590,42.970,74.640);
  relation["route"="bus"]["ref"="31"](42.865,74.590,42.970,74.640);
);
out body geom;`

const response = await fetch('https://overpass-api.de/api/interpreter', {
  method: 'POST',
  headers: {
    'content-type': 'application/x-www-form-urlencoded; charset=UTF-8',
    'user-agent': 'AkZharTransportPrototype/0.2 (educational vector extract)',
  },
  body: new URLSearchParams({ data: query }),
})

if (!response.ok) throw new Error(`Overpass returned ${response.status}: ${await response.text()}`)
await mkdir('data/map/source', { recursive: true })
await writeFile('data/map/source/overpass-akzhar-corridor.json', await response.text())
