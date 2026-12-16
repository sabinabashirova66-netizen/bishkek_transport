import { useEffect, useRef, useState } from 'react'
import maplibregl, { type MapGeoJSONFeature } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import type { Snapshot } from '../api/types'
import { numeric } from '../data/analysis'
import { qualityLabels, sourceLabel } from '../data/observations'

type Coordinate = [number, number]
type FeatureCollection = { type: 'FeatureCollection'; features: Array<{ type: 'Feature'; id?: string; properties: Record<string, unknown>; geometry: { type: string; coordinates: unknown } }> }
export type MapSelection = { kind: 'stop' | 'segment' | 'street'; title: string; subtitle: string; details: string[] }
  | { kind: 'vehicle'; id: string }

const DATA_ROOT = '/data/map'
const LOAD_RATIOS = import.meta.env.DEV ? [0.34, 0.39, 0.48, 0.57, 0.71, 0.79, 0.88, 0.94, 0.97, 0.91, 0.76, 0.63, 0.55, 0.46] : []

const distance = (from: Coordinate, to: Coordinate) => {
  const latitude = ((from[1] + to[1]) / 2) * Math.PI / 180
  const x = (to[0] - from[0]) * Math.PI / 180 * Math.cos(latitude)
  const y = (to[1] - from[1]) * Math.PI / 180
  return Math.hypot(x, y) * 6371000
}

function createPathIndex(coordinates: Coordinate[]) {
  const cumulative = [0]
  for (let index = 1; index < coordinates.length; index += 1) cumulative.push(cumulative[index - 1] + distance(coordinates[index - 1], coordinates[index]))
  return { coordinates, cumulative, total: cumulative[cumulative.length - 1] }
}

function pointAlong(path: ReturnType<typeof createPathIndex>, progress: number): Coordinate {
  const target = Math.max(0, Math.min(1, progress)) * path.total
  let index = 1
  while (index < path.cumulative.length && path.cumulative[index] < target) index += 1
  if (index >= path.coordinates.length) return path.coordinates[path.coordinates.length - 1]
  const start = path.cumulative[index - 1]
  const part = (target - start) / Math.max(1, path.cumulative[index] - start)
  return [
    path.coordinates[index - 1][0] + (path.coordinates[index][0] - path.coordinates[index - 1][0]) * part,
    path.coordinates[index - 1][1] + (path.coordinates[index][1] - path.coordinates[index - 1][1]) * part,
  ]
}

function segmentsFrom(route: FeatureCollection, stops: FeatureCollection, demo: boolean): FeatureCollection {
  const coordinates = route.features[0].geometry.coordinates as Coordinate[]
  return {
    type: 'FeatureCollection',
    features: stops.features.slice(0, -1).map((stop, index) => {
      const next = stops.features[index + 1]
      const start = Number(stop.properties.route_vertex)
      const finish = Number(next.properties.route_vertex)
      const loadRatio = demo ? LOAD_RATIOS[index] : undefined
      return {
        type: 'Feature',
        id: `segment-${index + 1}`,
        properties: {
          id: `segment-${index + 1}`,
          from: stop.properties.name,
          to: next.properties.name,
          load_ratio: loadRatio ?? null,
          status: loadRatio === undefined ? 'Нет данных о загрузке' : loadRatio >= 0.9 ? 'Перегрузка' : loadRatio >= 0.8 ? 'Высокая загрузка' : 'Нормальная загрузка',
        },
        geometry: { type: 'LineString', coordinates: coordinates.slice(start, finish + 1) },
      }
    }),
  }
}

function selectionFrom(feature: MapGeoJSONFeature): Exclude<MapSelection, { kind: 'vehicle' }> {
  const properties = feature.properties as Record<string, unknown>
  if (feature.layer.id === 'stops') return {
    kind: 'stop',
    title: String(properties.name),
    subtitle: `Остановка ${properties.sequence} · учебный коридор`,
    details: [
      `ID: ${properties.id}`,
      String(properties.coordinate_source),
      'Принадлежность точки маршруту № 31 не подтверждена официальной схемой.',
    ],
  }
  if (feature.layer.id === 'route-segments') return {
    kind: 'segment',
    title: `${properties.from} → ${properties.to}`,
    subtitle: String(properties.status),
    details: import.meta.env.DEV && typeof properties.load_ratio === 'number' ? [`Учебная загрузка: ${Math.round(Number(properties.load_ratio) * 100)}%`, 'Значение служит для проверки интерфейса и не является статистикой Бишкека.'] : [],
  }
  return {
    kind: 'street',
    title: String(properties.name || 'Улица без подписи'),
    subtitle: `Линия OpenStreetMap № ${properties.osm_id}`,
    details: [`Класс дороги: ${properties.highway}`, 'Геометрия: OpenStreetMap, ODbL 1.0.'],
  }
}

function popupContent(feature: MapGeoJSONFeature) {
  const selected = selectionFrom(feature)
  const content = document.createElement('div')
  const title = document.createElement('strong')
  const subtitle = document.createElement('span')
  title.textContent = selected.title
  subtitle.textContent = selected.subtitle
  content.append(title, subtitle)
  return content
}

export function LiveMap({ onSelection, demo, snapshot }: {
  demo: boolean; snapshot?: Snapshot; onSelection: (selection: MapSelection) => void
}) {
  const mapRef = useRef<maplibregl.Map>()
  const liveMarkers = useRef(new Map<string, maplibregl.Marker>())
  const containerRef = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading')

  useEffect(() => {
    if (!containerRef.current) return
    let disposed = false
    let map: maplibregl.Map | undefined
    let animationFrame = 0
    const markers: maplibregl.Marker[] = []
    const labels: maplibregl.Marker[] = []
    const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12 })

    Promise.all(['streets.geojson', 'route.geojson', 'stops.geojson'].map(async (filename) => {
      const response = await fetch(`${DATA_ROOT}/${filename}`)
      if (!response.ok) throw new Error(`Не удалось загрузить ${filename}`)
      return response.json() as Promise<FeatureCollection>
    })).then(([streets, route, stops]) => {
      if (disposed || !containerRef.current) return
      const routeSegments = segmentsFrom(route, stops, demo)
      const routeCoordinates = route.features[0].geometry.coordinates as Coordinate[]
      const path = createPathIndex(routeCoordinates)
      map = new maplibregl.Map({
        container: containerRef.current,
        center: [74.614, 42.916],
        zoom: 11.4,
        minZoom: 10.6,
        maxZoom: 17,
        attributionControl: false,
        locale: {
          'Map.Title': 'Карта',
          'NavigationControl.ZoomIn': 'Увеличить масштаб',
          'NavigationControl.ZoomOut': 'Уменьшить масштаб',
        },
        style: {
          version: 8,
          sources: {
            streets: { type: 'geojson', data: streets as never },
            segments: { type: 'geojson', data: routeSegments as never },
            stops: { type: 'geojson', data: stops as never },
          },
          layers: [
            { id: 'background', type: 'background', paint: { 'background-color': '#e9efec' } },
            { id: 'street-casing', type: 'line', source: 'streets', paint: { 'line-color': '#d2dbd7', 'line-width': ['interpolate', ['linear'], ['zoom'], 10, 2.4, 15, 8] } },
            { id: 'streets', type: 'line', source: 'streets', paint: { 'line-color': ['match', ['get', 'highway'], ['primary', 'trunk'], '#ffffff', ['secondary', 'tertiary'], '#f8faf8', '#f5f7f5'], 'line-width': ['interpolate', ['linear'], ['zoom'], 10, ['match', ['get', 'highway'], ['primary', 'trunk'], 1.8, 1], 15, ['match', ['get', 'highway'], ['primary', 'trunk'], 6.5, 3.5]] } },
            { id: 'route-shadow', type: 'line', source: 'segments', paint: { 'line-color': '#ffffff', 'line-width': 8, 'line-opacity': 0.82 } },
            { id: 'route-segments', type: 'line', source: 'segments', paint: { 'line-color': ['case', ['>=', ['coalesce', ['get', 'load_ratio'], 0], 0.9], '#c84f45', ['>=', ['coalesce', ['get', 'load_ratio'], 0], 0.8], '#d78a45', '#3f817b'], 'line-width': 5 } },
            { id: 'stops-halo', type: 'circle', source: 'stops', paint: { 'circle-radius': 6, 'circle-color': '#ffffff', 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 3 } },
            { id: 'stops', type: 'circle', source: 'stops', paint: { 'circle-radius': 4.5, 'circle-color': '#2f716c', 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 1.5 } },
          ],
        },
      })
      mapRef.current = map
      map.once('load', () => !disposed && setState('ready'))
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
      map.fitBounds([[74.607, 42.871], [74.627, 42.961]], { padding: 42, duration: 0 })

      const labelSpecs: Array<[string, Coordinate]> = [
        ['Ак-Жар', [74.6245, 42.9585]], ['ул. Элебесова', [74.6146, 42.941]], ['ул. Абдрахманова', [74.6095, 42.909]],
        ['пр. Жибек Жолу', [74.6145, 42.8864]], ['ул. Ибраимова', [74.6188, 42.8805]], ['пр. Чуй', [74.6144, 42.8747]],
      ]
      for (const [text, coordinate] of labelSpecs) {
        const element = document.createElement('span')
        element.className = 'street-label'
        element.textContent = text
        labels.push(new maplibregl.Marker({ element, anchor: 'center' }).setLngLat(coordinate).addTo(map))
      }

      const busSpecs = import.meta.env.DEV && demo ? [{ id: 'Б-31-04', load: 96, offset: 0.58 }, { id: 'Б-31-07', load: 84, offset: 0.34 }, { id: 'Б-31-02', load: 51, offset: 0.12 }] : []
      for (const bus of busSpecs) {
        const element = document.createElement('button')
        element.type = 'button'
        element.className = `bus-marker ${bus.load >= 90 ? 'critical' : bus.load >= 80 ? 'warning' : ''}`
        element.innerHTML = `<span>▰</span><strong>${bus.load}%</strong>`
        element.setAttribute('aria-label', `Автобус ${bus.id}, загрузка ${bus.load}%`)
        element.addEventListener('click', () => onSelection({ kind: 'segment', title: `Автобус ${bus.id}`, subtitle: `Загрузка ${bus.load}%`, details: ['Координата интерполируется вдоль дорожной полилинии.', 'Демонстрационное состояние, не городская телеметрия.'] }))
        markers.push(new maplibregl.Marker({ element, anchor: 'center' }).setLngLat(pointAlong(path, bus.offset)).addTo(map))
      }

      const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      const startedAt = performance.now()
      const animate = (now: number) => {
        busSpecs.forEach((bus, index) => markers[index].setLngLat(pointAlong(path, (bus.offset + (now - startedAt) / 110000) % 1)))
        if (!reducedMotion && !disposed) animationFrame = requestAnimationFrame(animate)
      }
      if (busSpecs.length) animate(startedAt)

      const interactiveLayers = ['stops', 'route-segments', 'streets']
      map.on('mousemove', (event) => {
        const feature = map?.queryRenderedFeatures(event.point, { layers: interactiveLayers })[0]
        if (!map) return
        map.getCanvas().style.cursor = feature ? 'pointer' : ''
        if (feature) popup.setLngLat(event.lngLat).setDOMContent(popupContent(feature)).addTo(map)
        else popup.remove()
      })
      map.on('click', (event) => {
        const feature = map?.queryRenderedFeatures(event.point, { layers: interactiveLayers })[0]
        if (feature) onSelection(selectionFrom(feature))
      })
    }).catch(() => !disposed && setState('error'))

    return () => {
      disposed = true
      cancelAnimationFrame(animationFrame)
      popup.remove()
      markers.forEach((marker) => marker.remove())
      labels.forEach((label) => label.remove())
      liveMarkers.current.forEach((marker) => marker.remove())
      liveMarkers.current.clear()
      mapRef.current = undefined
      map?.remove()
    }
  }, [onSelection, demo])

  useEffect(() => {
    const map = mapRef.current
    if (!map || state !== 'ready') return
    const markers = liveMarkers.current
    const visible = new Set<string>()
    for (const vehicle of snapshot?.vehicles ?? []) {
      const { position, vehicle_id: id, capacity } = vehicle
      if (!position || !Number.isFinite(position.longitude) || !Number.isFinite(position.latitude)) continue
      visible.add(id)
      let marker = markers.get(id)
      if (!marker) {
        const element = document.createElement('button')
        element.type = 'button'
        element.dataset.vehicleId = id
        element.addEventListener('click', (event) => {
          event.stopPropagation()
          onSelection({ kind: 'vehicle', id })
        })
        marker = new maplibregl.Marker({ element, anchor: 'center' }).setLngLat([position.longitude, position.latitude]).addTo(map)
        markers.set(id, marker)
      }
      const load = numeric(vehicle.load)
      const ratio = load === null || capacity <= 0 ? null : Math.round(load / capacity * 100)
      const element = marker.getElement()
      const loadClass = ratio === null ? 'unknown' : ratio >= 90 ? 'critical' : ratio >= 80 ? 'warning' : ''
      element.className = `bus-marker ${loadClass}`
      element.textContent = ratio === null ? '—' : `${ratio}%`
      const description = `Автобус ${id}, ${ratio === null ? 'Нет данных' : `${load} из ${capacity} пасс.`}`
      element.setAttribute('aria-label', description)
      element.title = `${description} · ${sourceLabel(vehicle.load.source)} · Качество: ${qualityLabels[vehicle.load.confidence]}`
      marker.setLngLat([position.longitude, position.latitude])
    }
    for (const [id, marker] of markers) {
      if (visible.has(id)) continue
      marker.remove()
      markers.delete(id)
    }
  }, [onSelection, snapshot, state])

  return <>
    <div className="live-map-wrap">
      <div ref={containerRef} className="live-map" aria-label="Интерактивная карта учебного коридора Ак-Жар — улица Ибраимова" />
      {state === 'loading' && <div className="map-loading" role="status"><span className="spinner" /><strong>Загружаем локальную карту</strong><small>Улицы, остановки и линия маршрута</small></div>}
      {state === 'error' && <div className="map-loading map-load-error" role="alert"><strong>Карта не загрузилась</strong><small>Проверьте доступность файлов карты на локальном сервере.</small></div>}
    </div>
    <div className="map-footer">
      <span>Учебный коридор Ак-Жар — ул. Ибраимова</span>
      <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© Участники OpenStreetMap · ODbL</a>
      {(snapshot || import.meta.env.DEV && demo) && <div className="map-legend" aria-label="Легенда загрузки">
        <span>Загрузка автобуса</span><span><i />до 79%</span><span><i className="warning" />80–89%</span><span><i className="critical" />от 90%</span><span>— Нет данных</span>
      </div>}
    </div>
  </>
}
