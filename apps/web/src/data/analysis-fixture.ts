import type { DataValue, Network, Snapshot, StopMeasurement } from '../api/types'

export function fixtureSnapshot(network: Network): Snapshot {
  const route = network.routes[0]
  const [first, middle, last] = route.stop_sequence.map((stop) => stop.stop_id)
  const measured = (value: number, unit = 'passengers', source = 'door_counters'): DataValue => ({ value, unit, source, status: 'measured', confidence: 'high' })
  const missing = (unit: string): DataValue => ({ value: null, unit, status: 'unavailable', confidence: 'insufficient_data' })
  const arrival = (minute: number) => new Date(Date.UTC(2026, 11, 5, 1, minute)).toISOString()
  const row = (trip: number, stop_id: string, minute: number, boardings: number, alightings: number, load: number, interval?: number): StopMeasurement => ({
    vehicle_id: `b3-demo-bus-${trip}`, trip_id: `Учебный рейс ${trip}`, stop_id, arrival_at: arrival(minute),
    boardings: { ...measured(boardings), censored: load === 70 },
    alightings: measured(alightings),
    load_after: measured(load, 'passengers', 'derived_from_counters'),
    headway_minutes: interval === undefined ? missing('minutes') : measured(interval, 'minutes', 'GPS'),
  })
  const measurements = [
    row(1, first, 5, 64, 0, 64),
    row(1, middle, 9, 7, 1, 70),
    row(1, last, 13, 0, 10, 60),
    row(2, first, 16, 66, 0, 66, 11),
    row(2, middle, 20, 5, 1, 70, 11),
    row(2, last, 24, 0, 8, 62, 11),
    { ...row(3, middle, 34, 0, 0, 0, 14), load_after: missing('passengers'), alightings: missing('passengers') },
  ]
  return {
    run_id: 'b3-demo-snapshot', sequence: 3, status: 'running', simulation_time: arrival(35), data_quality: 'medium',
    measurements,
    vehicles: [1, 2].map((trip) => ({
      vehicle_id: `b3-demo-bus-${trip}`, trip_id: `Учебный рейс ${trip}`, capacity: 70,
      position_quality: 'insufficient_data', load: missing('passengers'),
    })),
    estimates: [
      { stop_id: middle, direction_id: route.direction_id, window_start: arrival(15), window_end: arrival(30),
        passengers_per_hour: { value: 48, lower: 36, upper: 60, unit: 'passengers/hour', source: 'История полностью обслуженных остановок', status: 'estimated', confidence: 'low' },
        sample_count: 3, basis: 'Сопоставимые 15-минутные окна' },
      { stop_id: middle, direction_id: route.direction_id, window_start: arrival(30), window_end: arrival(45),
        passengers_per_hour: missing('passengers/hour'), sample_count: 0, basis: 'Недостаточно наблюдений' },
    ],
    alerts: [],
  }
}
