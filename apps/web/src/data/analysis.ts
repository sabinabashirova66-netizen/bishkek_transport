import type { DataValue, Network, Snapshot, StopMeasurement } from '../api/types'

export function numeric(value: DataValue): number | null {
  return value.status !== 'unavailable' && typeof value.value === 'number' && Number.isFinite(value.value) ? value.value : null
}

export function analysisData(snapshot: Snapshot, network?: Network) {
  const stops = new Map(network?.stops.map((stop) => [stop.id, stop.name]))
  for (const { stop_id } of [...snapshot.measurements, ...snapshot.estimates]) {
    if (!stops.has(stop_id)) stops.set(stop_id, stop_id)
  }

  const nextStops = new Map<string, Set<string | undefined>>()
  for (const route of network?.routes ?? []) {
    const ordered = [...route.stop_sequence].sort((a, b) => a.sequence - b.sequence)
    ordered.forEach(({ stop_id }, index) => {
      const options = nextStops.get(stop_id) ?? new Set<string | undefined>()
      options.add(ordered[index + 1]?.stop_id)
      nextStops.set(stop_id, options)
    })
  }
  const capacities = new Map(snapshot.vehicles.map(({ vehicle_id, capacity }) => [vehicle_id, capacity]))
  return {
    stops,
    stopName: (id: string) => stops.get(id) ?? id,
    nextStop: (id: string) => {
      const options = nextStops.get(id)
      return options?.size === 1 ? [...options][0] : undefined
    },
    capacity: (row: StopMeasurement) => capacities.get(row.vehicle_id),
    measurements: [...snapshot.measurements].sort((a, b) => Date.parse(a.arrival_at) - Date.parse(b.arrival_at)),
  }
}

export function fullTripSequences(rows: StopMeasurement[], capacity: (row: StopMeasurement) => number | undefined) {
  const sequences: StopMeasurement[][] = []
  let consecutive: StopMeasurement[] = []
  const seen = new Set<string>()
  for (const row of rows) {
    if (seen.has(row.trip_id)) continue
    seen.add(row.trip_id)
    const load = numeric(row.load_after)
    const seats = capacity(row)
    const full = row.boardings.censored || (
      row.load_after.status === 'measured' && seats !== undefined && seats > 0 && load !== null && load >= seats
    )
    if (!full) {
      consecutive = []
      continue
    }
    consecutive.push(row)
    if (consecutive.length === 2) sequences.push(consecutive)
  }
  return sequences
}
