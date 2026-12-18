import { useEffect, useRef, useState } from 'react'
import maplibregl, { type MapGeoJSONFeature } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import type { DriverView, Snapshot } from '../api/types'
import { numeric } from '../data/analysis'
import { affectedLine, capacityProblem, reserveBus, sourceLine, transferBus, transferPoint, type TrainingLineId } from '../data/training-lines'
import { loadLevel, loadPercent, vehicleName } from '../data/vehicles'
import { qualityLabels, sourceLabel } from '../data/observations'

type Coordinate = [number, number]
type FeatureCollection = { type: 'FeatureCollection'; features: Array<{ type: 'Feature'; id?: string; properties: Record<string, unknown>; geometry: { type: string; coordinates: unknown } }> }
export type MapSelection = { kind: 'stop' | 'segment' | 'street'; title: string; subtitle: string; details: string[] }
  | { kind: 'vehicle'; id: string }
  | { kind: 'traffic'; fromStopId: string; toStopId: string }

export type TrainingMapSelection = { lineId: TrainingLineId; kind: 'line' | 'problem' | 'transfer' | 'bus'; name?: string }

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
          from_stop_id: stop.properties.id,
          to_stop_id: next.properties.id,
          load_ratio: loadRatio ?? null,
          status: loadRatio === undefined ? 'Нет данных о загрузке' : loadRatio >= 0.9 ? 'Перегрузка' : loadRatio >= 0.8 ? 'Высокая загрузка' : 'Нормальная загрузка',
        },
        geometry: { type: 'LineString', coordinates: coordinates.slice(start, finish + 1) },
      }
    }),
  }
}

function selectionFrom(feature: MapGeoJSONFeature): Extract<MapSelection, { title: string }> {
  const properties = feature.properties as Record<string, unknown>
  if (feature.layer.id === 'stops') return {
    kind: 'stop',
    title: String(properties.name),
    subtitle: 'Остановка учебного маршрута',
    details: [],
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
    subtitle: 'Улица · OpenStreetMap',
    details: [],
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

export function LiveMap({ onSelection, demo, snapshot, onTrainingSelection, trainingLine, trainingProblem, reserveReleased, driverView, driverHoldStopId }: {
  demo: boolean; snapshot?: Snapshot; onSelection?: (selection: MapSelection) => void
  onTrainingSelection?: (selection: TrainingMapSelection) => void
  trainingLine?: TrainingLineId; trainingProblem?: boolean; reserveReleased?: boolean
  driverView?: DriverView; driverHoldStopId?: string
}) {
  const training = Boolean(onTrainingSelection)
  const driverVehicleId = driverView?.vehicle_id
  const driver = Boolean(driverVehicleId)
  const driverLine = driverView?.route_id === 'route-31u-training' ? sourceLine.id
    : driverView?.route_id === 'route-32u-training' ? affectedLine.id : undefined
  const twoLines = training || Boolean(snapshot?.lines?.length || driverLine)
  const mapRef = useRef<maplibregl.Map>()
  const liveMarkers = useRef(new Map<string, maplibregl.Marker>())
  const containerRef = useRef<HTMLDivElement>(null)
  const fitRoute = useRef<() => void>()
  const stopCoordinates = useRef(new Map<string, Coordinate>())
  const segmentGeometries = useRef(new Map<string, FeatureCollection['features'][number]>())
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading')

  useEffect(() => {
    if (!containerRef.current) return
    setState('loading')
    let disposed = false
    let map: maplibregl.Map | undefined
    let animationFrame = 0
    const markers: maplibregl.Marker[] = []
    const labels: maplibregl.Marker[] = []
    const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12 })

    const localLayer = async (filename: string): Promise<FeatureCollection> => {
      const response = await fetch(`${DATA_ROOT}/${filename}`)
      if (!response.ok) throw new Error(`Не удалось загрузить ${filename}`)
      return response.json()
    }
    const mapBase = localLayer('bishkek.geojson').catch(() => localLayer('streets.geojson'))
    Promise.all([mapBase, localLayer('route.geojson'), localLayer('stops.geojson')]).then(([streets, route, stops]) => {
      if (disposed || !containerRef.current) return
      const routeSegments = segmentsFrom(route, stops, demo)
      segmentGeometries.current = new Map(routeSegments.features.map((feature) => [
        `${feature.properties.from_stop_id}:${feature.properties.to_stop_id}`, feature,
      ]))
      stopCoordinates.current = new Map(stops.features.map(({ properties, geometry }) => [
        String(properties.id), geometry.coordinates as Coordinate,
      ]))
      const routeCoordinates = route.features[0].geometry.coordinates as Coordinate[]
      const path = createPathIndex(routeCoordinates)
      const junction = stops.features.find((stop) => stop.properties.id === 'stop-vitebskaya')
      const junctionVertex = Number(junction?.properties.route_vertex)
      const nextVertex = Number(stops.features.find((stop) => stop.properties.id === 'stop-fere')?.properties.route_vertex ?? junctionVertex + 4)
      const trainingRoutes: FeatureCollection = {
        type: 'FeatureCollection',
        features: [
          { type: 'Feature', properties: { line: sourceLine.id }, geometry: {
            type: 'LineString', coordinates: routeCoordinates.slice(0, junctionVertex + 1),
          } },
          { type: 'Feature', properties: { line: affectedLine.id }, geometry: { type: 'LineString', coordinates: routeCoordinates.slice(junctionVertex) } },
        ],
      }
      const driverRoute = driverLine && trainingRoutes.features.find((feature) => feature.properties.line === driverLine)
      if (driverRoute) trainingRoutes.features = [driverRoute]
      const visibleStops = driverRoute ? {
        ...stops,
        features: stops.features.filter((feature) => {
          const vertex = Number(feature.properties.route_vertex)
          return driverLine === sourceLine.id ? vertex <= junctionVertex : vertex >= junctionVertex
        }),
      } : stops
      map = new maplibregl.Map({
        container: containerRef.current,
        center: [74.614, 42.916],
        zoom: 11.4,
        minZoom: 10.6,
        maxZoom: 17,
        dragRotate: false,
        touchPitch: false,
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
            traffic: { type: 'geojson', data: { type: 'FeatureCollection', features: [] } },
            stops: { type: 'geojson', data: visibleStops as never },
            trainingLines: { type: 'geojson', data: trainingRoutes as never },
            trainingProblem: { type: 'geojson', data: {
              type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: routeCoordinates.slice(junctionVertex, nextVertex + 1) },
            } },
          },
          layers: [
            { id: 'background', type: 'background', paint: { 'background-color': '#edf0eb' } },
            { id: 'parks', type: 'fill', source: 'streets', filter: ['==', ['get', 'kind'], 'park'],
              paint: { 'fill-color': '#cedebd' } },
            { id: 'water', type: 'fill', source: 'streets', filter: ['==', ['get', 'kind'], 'water'],
              paint: { 'fill-color': '#b4d4e4' } },
            { id: 'waterways', type: 'line', source: 'streets', filter: ['==', ['get', 'kind'], 'waterway'],
              paint: { 'line-color': '#91bed7', 'line-width': ['interpolate', ['linear'], ['zoom'], 10, 1, 15, 3] } },
            { id: 'railways', type: 'line', source: 'streets', filter: ['==', ['get', 'kind'], 'rail'],
              paint: { 'line-color': '#a29ca2', 'line-width': 1.5, 'line-dasharray': [4, 3] } },
            { id: 'street-casing', type: 'line', source: 'streets', filter: ['!=', ['get', 'highway'], null], layout: { 'line-cap': 'round', 'line-join': 'round' },
              paint: { 'line-color': '#c7cec8', 'line-width': ['interpolate', ['linear'], ['zoom'], 10, 1.15, 15, 6] } },
            { id: 'streets', type: 'line', source: 'streets', filter: ['!=', ['get', 'highway'], null], layout: { 'line-cap': 'round', 'line-join': 'round' },
              paint: { 'line-color': '#fff', 'line-width': ['interpolate', ['linear'], ['zoom'], 10, .85, 15, 5] } },
            { id: 'major-streets', type: 'line', source: 'streets',
              filter: ['match', ['coalesce', ['get', 'highway'], ''], ['trunk', 'primary', 'secondary', 'tertiary'], true, false],
              layout: { 'line-cap': 'round', 'line-join': 'round' },
              paint: { 'line-color': '#ccba97', 'line-width': ['interpolate', ['linear'], ['zoom'], 10, 2, 15, 9] } },
            { id: 'major-street-fill', type: 'line', source: 'streets',
              filter: ['match', ['coalesce', ['get', 'highway'], ''], ['trunk', 'primary', 'secondary', 'tertiary'], true, false],
              layout: { 'line-cap': 'round', 'line-join': 'round' },
              paint: { 'line-color': '#fff4dc', 'line-width': ['interpolate', ['linear'], ['zoom'], 10, 1.25, 15, 7] } },
            ...(twoLines ? [
              { id: 'training-outline', type: 'line', source: 'trainingLines', paint: { 'line-color': '#fff', 'line-width': 9 } },
              { id: 'training-lines', type: 'line', source: 'trainingLines', paint: {
                'line-color': ['match', ['get', 'line'], sourceLine.id, '#176397', '#6a4794'],
                'line-width': 5,
              } },
              { id: 'training-problem', type: 'line', source: 'trainingProblem', paint: {
                'line-color': '#b32339', 'line-width': 7, 'line-dasharray': [1, 1], 'line-opacity': training ? 1 : 0,
              } },
            ] satisfies maplibregl.LayerSpecification[] : [
              { id: 'route-shadow', type: 'line', source: 'segments', paint: { 'line-color': '#ffffff', 'line-width': 8, 'line-opacity': 0.82 } },
              { id: 'route-segments', type: 'line', source: 'segments', paint: { 'line-color': ['case', ['>=', ['coalesce', ['get', 'load_ratio'], 0], 0.9], '#c84f45', ['>=', ['coalesce', ['get', 'load_ratio'], 0], 0.8], '#d78a45', '#3f817b'], 'line-width': 5 } },
            ] satisfies maplibregl.LayerSpecification[]),
              { id: 'traffic-delays', type: 'line', source: 'traffic', paint: {
                'line-color': '#9d5300', 'line-width': 5, 'line-offset': 6, 'line-dasharray': [1, 1],
              } },
              { id: 'stops-halo', type: 'circle', source: 'stops', paint: { 'circle-radius': 6, 'circle-color': '#ffffff', 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 3 } },
              { id: 'stops', type: 'circle', source: 'stops', paint: { 'circle-radius': 4.5, 'circle-color': '#2f716c', 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 1.5 } },
          ],
        },
      })
      mapRef.current = map
      map.once('load', () => !disposed && setState('ready'))
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
      map.addControl(new maplibregl.ScaleControl({ maxWidth: 100 }), 'bottom-left')
      const visibleRoute = driverRoute ? driverRoute.geometry.coordinates as Coordinate[] : routeCoordinates
      const bounds = visibleRoute.reduce((value, point) => value.extend(point), new maplibregl.LngLatBounds())
      fitRoute.current = () => map?.fitBounds(bounds, {
        padding: driver ? { top: 68, left: 35, right: 35, bottom: 35 } : 42, duration: 0,
      })
      fitRoute.current()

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

      if (onTrainingSelection) {
        const trainingMap = map
        const pin = (position: Coordinate, label: string, caption: string, style: string, selection: TrainingMapSelection, offset?: Coordinate) => {
          const element = document.createElement('button')
          element.type = 'button'
          element.className = `training-pin ${style}`
          element.textContent = caption
          element.setAttribute('aria-label', label)
          element.title = label
          element.addEventListener('click', (event) => {
            event.stopPropagation()
            onTrainingSelection(selection)
          })
          markers.push(new maplibregl.Marker({ element, offset }).setLngLat(position).addTo(trainingMap))
        }
        pin(pointAlong(path, 0.26), `${transferBus}, загрузка ${sourceLine.load}%, линия ${sourceLine.id}`, `${sourceLine.load}%`, 'stable',
          { lineId: sourceLine.id, kind: 'bus', name: transferBus })
        pin(transferPoint.position, `Автобус ${capacityProblem.bus}, дефицит вместимости`, `${affectedLine.load}%`, 'critical',
          { lineId: affectedLine.id, kind: 'problem' }, [34, -9])
        pin(transferPoint.position, `Точка перехода · ${transferPoint.name}`, '↔', 'transfer',
          { lineId: affectedLine.id, kind: 'transfer' })

        map.on('click', (event) => {
          const feature = map?.queryRenderedFeatures(event.point, { layers: ['training-problem', 'training-lines'] })[0]
          const place = map?.queryRenderedFeatures(event.point, { layers: ['stops', 'streets'] })[0]
          if (place) popup.setLngLat(event.lngLat).setDOMContent(popupContent(place)).addTo(trainingMap)
          else popup.remove()
          if (feature?.layer.id === 'training-problem') onTrainingSelection({ lineId: affectedLine.id, kind: 'problem' })
          else if (feature) onTrainingSelection({ lineId: feature.properties.line as TrainingLineId, kind: 'line' })
        })
        return
      }

      const busSpecs = import.meta.env.DEV && demo ? [{ id: 'Б-31-04', load: 96, offset: 0.58 }, { id: 'Б-31-07', load: 84, offset: 0.34 }, { id: 'Б-31-02', load: 51, offset: 0.12 }] : []
      for (const bus of busSpecs) {
        const element = document.createElement('button')
        element.type = 'button'
        element.className = `bus-marker ${bus.load >= 90 ? 'critical' : bus.load >= 80 ? 'warning' : ''}`
        element.innerHTML = `<span>▰</span><strong>${bus.load}%</strong>`
        element.setAttribute('aria-label', `Автобус ${bus.id}, загрузка ${bus.load}%`)
        element.addEventListener('click', () => onSelection?.({ kind: 'segment', title: `Автобус ${bus.id}`, subtitle: `Загрузка ${bus.load}%`, details: ['Координата интерполируется вдоль дорожной полилинии.', 'Демонстрационное состояние, не городская телеметрия.'] }))
        markers.push(new maplibregl.Marker({ element, anchor: 'center' }).setLngLat(pointAlong(path, bus.offset)).addTo(map))
      }

      const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      const startedAt = performance.now()
      const animate = (now: number) => {
        busSpecs.forEach((bus, index) => markers[index].setLngLat(pointAlong(path, (bus.offset + (now - startedAt) / 110000) % 1)))
        if (!reducedMotion && !disposed) animationFrame = requestAnimationFrame(animate)
      }
      if (busSpecs.length) animate(startedAt)

      const interactiveLayers = twoLines ? ['stops', 'traffic-delays', 'streets'] : ['stops', 'traffic-delays', 'route-segments', 'streets']
      const interactiveFeature = (point: maplibregl.Point) => map?.queryRenderedFeatures(point, { layers: interactiveLayers })[0]
      map.on('mousemove', (event) => {
        const feature = interactiveFeature(event.point)
        if (!map) return
        map.getCanvas().style.cursor = feature ? 'pointer' : ''

      })
      map.on('click', (event) => {
        const feature = interactiveFeature(event.point)
        if (feature?.layer.id === 'traffic-delays') {
          onSelection?.({ kind: 'traffic', fromStopId: feature.properties.from_stop_id, toStopId: feature.properties.to_stop_id })
        } else if (feature) onSelection?.(selectionFrom(feature))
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
      fitRoute.current = undefined
      mapRef.current = undefined
      map?.remove()
    }
  }, [onSelection, demo, driver, driverLine, training, twoLines, onTrainingSelection])

  const roadDelays = snapshot?.road_delays
  useEffect(() => {
    if (state !== 'ready') return
    const overlay = mapRef.current?.getSource<maplibregl.GeoJSONSource>('traffic')
    if (!overlay) return
    const features = (roadDelays ?? []).flatMap(({ from_stop_id, to_stop_id }) => {
      const segment = segmentGeometries.current.get(`${from_stop_id}:${to_stop_id}`)
      return segment ? [segment] : []
    })
    overlay.setData({ type: 'FeatureCollection', features } as never)
  }, [roadDelays, state])

  useEffect(() => {
    const map = mapRef.current
    if (!training || !map || state !== 'ready') return
    map.setPaintProperty('training-lines', 'line-width', ['case', ['==', ['get', 'line'], trainingLine ?? ''], 6, 4])
    map.setPaintProperty('training-lines', 'line-opacity', ['case', ['==', ['get', 'line'], trainingLine ?? ''], 1, 0.76])
    map.setPaintProperty('training-problem', 'line-opacity', trainingProblem ? 1 : 0.32)
    if (!reserveReleased) return
    const element = document.createElement('span')
    element.className = 'training-pin reserve'
    element.textContent = 'Резерв'
    element.title = reserveBus
    const marker = new maplibregl.Marker({ element }).setLngLat(transferPoint.position).setOffset([33, 23]).addTo(map)
    return () => { marker.remove() }
  }, [training, state, trainingLine, trainingProblem, reserveReleased])

  useEffect(() => {
    const map = mapRef.current
    if (!map || state !== 'ready') return
    const markers = liveMarkers.current
    const visible = new Set<string>()
    const vehicles = driverView ? [...(driverView.vehicle ? [driverView.vehicle] : []), ...driverView.peers]
      : snapshot?.vehicles ?? []
    for (const vehicle of vehicles) {
      const { position, vehicle_id: id } = vehicle
      if (!position || !Number.isFinite(position.longitude) || !Number.isFinite(position.latitude)) continue
      visible.add(id)
      let marker = markers.get(id)
      if (!marker) {
        const element = document.createElement('button')
        element.type = 'button'
        element.dataset.vehicleId = id
        element.addEventListener('click', (event) => {
          event.stopPropagation()
          onSelection?.({ kind: 'vehicle', id })
        })
        marker = new maplibregl.Marker({ element, anchor: 'center' }).setLngLat([position.longitude, position.latitude]).addTo(map)
        markers.set(id, marker)
        if (id === driverVehicleId) element.style.zIndex = '2'
      }
      const element = marker.getElement()
      const own = id === driverVehicleId
      if (driver) {
        element.className = `bus-marker driver-bus-marker${own ? ' own-bus' : ''}`
        const name = own ? `Ваш автобус · ${vehicleName(id)}` : vehicleName(id)
        element.textContent = own ? 'ВЫ' : vehicleName(id).replace(/^Автобус /, '')
        element.setAttribute('aria-label', name)
        element.title = name
      } else if ('load' in vehicle) {
        const { capacity } = vehicle
        const load = numeric(vehicle.load)
        const ratio = loadPercent(load, capacity)
        element.className = `bus-marker ${loadLevel(ratio)}`
        element.textContent = ratio === null ? '—' : `${ratio}%`
        const description = `${vehicleName(id)} · ${ratio === null ? 'Нет данных о заполненности салона' : `занято ${ratio}% мест · ${load} из ${capacity}`}`
        element.setAttribute('aria-label', description)
        element.title = `${description} · ${sourceLabel(vehicle.load.source)} · Качество: ${qualityLabels[vehicle.load.confidence]}`
      }
      marker.setLngLat([position.longitude, position.latitude])
    }
    for (const [id, marker] of markers) {
      if (visible.has(id)) continue
      marker.remove()
      markers.delete(id)
    }
  }, [driver, driverVehicleId, driverView, onSelection, snapshot, state])

  useEffect(() => {
    const map = mapRef.current
    const stop = driverHoldStopId && stopCoordinates.current.get(driverHoldStopId)
    if (!map || !stop || state !== 'ready') return
    const element = document.createElement('span')
    element.className = 'driver-hold-marker'
    element.textContent = 'Ожидание'
    const marker = new maplibregl.Marker({ element, anchor: 'bottom-left', offset: [3, -4] }).setLngLat(stop).addTo(map)
    return () => { marker.remove() }
  }, [driverHoldStopId, state])

  const ownPosition = driverView?.vehicle?.position

  return <>
    <div className="live-map-wrap">
      <div ref={containerRef} className="live-map" aria-label={driver ? 'Карта автобусов вашей линии' : training ? 'Интерактивная карта двух учебных линий' : 'Интерактивная карта учебного коридора Ак-Жар — улица Ибраимова'} />
      {state === 'ready' && <div className="map-fit-controls">
        {driver && ownPosition && <button type="button" className="button secondary" onClick={() => {
          mapRef.current?.easeTo({ center: [ownPosition.longitude, ownPosition.latitude], zoom: 14 })
        }}>Мой автобус</button>}
        <button type="button" className="button secondary" onClick={() => fitRoute.current?.()}>Весь маршрут</button>
      </div>}
      {state === 'loading' && <div className="map-loading" role="status"><span className="spinner" /><strong>Загружаем локальную карту</strong><small>Улицы, остановки и линия маршрута</small></div>}
      {state === 'error' && <div className="map-loading map-load-error" role="alert"><strong>Карта не загрузилась</strong><small>Проверьте доступность файлов карты на локальном сервере.</small></div>}
    </div>
    <div className="map-footer">
      {!driver && (twoLines ? <div className="training-legend" aria-label="Легенда карты">
        <span><i />31У</span><span><i />32У</span>{training && <span><b>↔</b> Точка перехода</span>}
      </div> : <span>Учебный коридор Ак-Жар — ул. Ибраимова</span>)}
      <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© Участники OpenStreetMap · ODbL</a>
      {Boolean(roadDelays?.length) && <span className="traffic-legend"><i /> Дорожная задержка · симуляция</span>}
      {driver && <div className="map-legend driver-map-legend">
        <span><b>ВЫ</b> Ваш автобус</span><span><b>№</b> Автобус вашей линии</span>
      </div>}
      {!driver && (training || snapshot || import.meta.env.DEV && demo) && <div className="map-legend" aria-label="Заполненность салона">
        <strong>Процент на автобусе — доля занятых мест</strong><span><i />до 79%</span><span><i className="warning" />80–89%</span><span><i className="critical" />от 90%</span><span>— Нет данных</span>
      </div>}
    </div>
  </>
}
