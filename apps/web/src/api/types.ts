// Типы API диспетчерской, включая параметры и наблюдения A8.
export type Confidence = 'high' | 'medium' | 'low' | 'insufficient_data'
export type ValueStatus = 'measured' | 'estimated' | 'unavailable'
export type Policy = 'FIXED' | 'HEADWAY' | 'CAPACITY_AWARE'
export type RunStatus = 'created' | 'running' | 'paused' | 'completed' | 'failed'
export interface ApiErrorBody { code: string; message: string; details?: Record<string, unknown> | null }
export interface Health { status: 'ok' | 'degraded'; database: 'ok' | 'unavailable' }
export interface Position { longitude: number; latitude: number }
export interface Stop { id: string; name: string; position: Position; provenance: 'verified' | 'scenario' }
export interface RouteStop { stop_id: string; sequence: number }
export interface Route { id: string; name: string; direction_id: string; stop_sequence: RouteStop[]; geometry?: Record<string, unknown> | null; provenance: 'verified' | 'scenario' }
export interface Network { version: string; stops: Stop[]; routes: Route[]; road_segments?: Record<string, unknown> | null; approved_turnbacks: string[]; attribution: string }
export type ObservationMode = 'door' | 'fare_complete' | 'fare_partial' | 'sensor_failure'
export interface RunSettings {
  traffic_jitter_seconds?: number
  demand_passengers_per_hour: number
  capacity: number
  active_vehicles: number
  reserve_vehicles: number
  observation_mode: ObservationMode
  fare_miss_rate: number
  door_counter_failure: boolean
}
export interface Observation {
  primary_source: 'door_counters' | 'fare' | 'none'
  coverage: 'complete' | 'partial' | 'unavailable'
  agreement: 'consistent' | 'conflict' | 'not_checked'
  fare_entries?: number | null
  fare_exits?: number | null
  reason?: string | null
}
export interface Scenario { id: string; title: string; description: string; route_id: string; time_zone?: 'Asia/Bishkek'; config_version: string; illustrative?: boolean; parameter_labels?: Record<string, string>; defaults?: RunSettings }
export interface ScenarioCatalog { items: Scenario[] }
export interface DataValue { value?: number | null; unit: string; status: ValueStatus; confidence: Confidence; source?: string | null; observed_at?: string | null; lower?: number | null; upper?: number | null; censored?: boolean }
export interface VehicleState { vehicle_id: string; trip_id?: string | null; position?: Position | null; position_quality: Confidence; load: DataValue; capacity: number; next_stop_id?: string | null; stopped_at_id?: string | null; departure_seconds?: number | null; hold_departure_seconds?: number | null; route_id?: string | null; origin_route_id?: string | null }
export interface StopMeasurement { vehicle_id: string; trip_id: string; stop_id: string; arrival_at: string; boardings: DataValue; alightings: DataValue; load_after: DataValue; headway_minutes: DataValue; observation?: Observation | null }
export interface DemandEstimate { stop_id: string; direction_id: string; window_start: string; window_end: string; passengers_per_hour: DataValue; sample_count: number; basis: string }
export interface Alert { id: string; kind: 'HEADWAY_IRREGULARITY' | 'CAPACITY_RISK' | 'DATA_QUALITY'; severity: 'info' | 'warning' | 'critical'; message: string; stop_id?: string | null; evidence_ids: string[] }
export interface DriverHold { id: string; vehicle_id: string; stop_id: string; seconds: number }
export interface DriverCommandCreate { kind: 'HOLD' | 'TRANSFER' | 'RETURN_TRANSFER'; vehicle_id: string; trip_id: string; stop_id: string }
export interface DriverCommand extends DriverCommandCreate {
  id: string
  seconds: number
  source_route_id?: string | null
  destination_route_id?: string | null
  acknowledged_at?: string | null
  execution_status: 'pending' | 'applied' | 'failed'
}
export interface CommandAvailability {
  vehicle_id: string
  hold_stop_id?: string | null
  hold_reason?: string | null
  transfer_reason?: string | null
  return_reason?: string | null
}
export interface LineState {
  route_id: string
  active_vehicle_count: number
  target_headway_seconds: number | null
  measured_headway_seconds: number | null
  max_load_ratio?: number | null
  priority_score?: number | null
  donor_protected_reason?: string | null
}
export interface RoadDelay {
  from_stop_id: string
  to_stop_id: string
  base_seconds: number
  extra_seconds: number
}
export interface Snapshot { run_id: string; sequence: number; status: RunStatus; simulation_time: string; vehicles: VehicleState[]; measurements: StopMeasurement[]; estimates: DemandEstimate[]; alerts: Alert[]; data_quality: Confidence; route_id?: string | null; target_headway_seconds?: number | null; active_vehicle_count?: number | null; available_reserve_count?: number | null; driver_holds?: DriverHold[]
  road_delays?: RoadDelay[]
  driver_commands?: DriverCommand[]
  lines?: LineState[]
  command_availability?: CommandAvailability[]
  transfer_stop_id?: string | null
  transfer_destination_route_id?: string | null
}
export interface RunCreate { scenario_id: string; policy: Policy; seed: number; run_mode?: 'manual'; overrides?: Record<string, string | number | boolean> }
export interface Run extends Omit<RunCreate, 'run_mode'> { run_mode?: 'manual' | 'automatic'; observation_mode?: ObservationMode; fare_miss_rate?: number; id: string; status: RunStatus; created_at: string; simulation_time?: string | null; model_version: string; config_version: string; manifest_hash?: string | null; speed?: number }
export type RunMode = 'manual' | 'automatic'
export interface RunFilters { scenario_id?: string; status?: RunStatus; run_mode?: RunMode }
export interface CatalogRun {
  id: string
  scenario_id: string
  policy: Policy
  seed: number
  status: RunStatus
  run_mode: RunMode
  created_at: string
  manifest_hash: string | null
  experiment_group_id: string | null
}
export interface RunPage { items: CatalogRun[]; next_after: string | null }
export interface AdvanceRequest { simulation_seconds: number }
export interface ControlRequest { action: 'run' | 'pause' | 'resume'; speed?: number | null }
export interface Forecast {
  headway_minutes?: DataValue | null
  load_ratio?: DataValue | null
  capacity_risk?: DataValue | null
  in_vehicle_delay_minutes?: DataValue | null
  source_headway_minutes?: DataValue | null
  destination_headway_minutes?: DataValue | null
}
export interface Recommendation { id: string; run_id: string; kind: 'NO_ACTION' | 'HOLD' | 'DISPATCH_RESERVE' | 'PLAN_FREQUENCY_CHANGE' | 'SHORT_TURN' | 'PLAN_FEEDER' | 'TRANSFER'; status: 'available' | 'unavailable' | 'expired' | 'decided'; reason: string; evidence_ids: string[]; forecast?: Forecast | null; constraints: string[]; unavailable_reason?: string | null; calculation_version: string; expires_at: string }
export interface RecommendationList { items: Recommendation[] }
export interface DecisionCreate { recommendation_id: string; choice: 'accept' | 'reject'; reason?: string | null; actor: string }
export interface Decision extends DecisionCreate { id: string; run_id: string; decided_at: string; execution_status: 'not_applicable' | 'pending' | 'applied' | 'failed' }
export interface RunEvent { sequence: number; run_id: string; occurred_at: string; kind: string; payload: Record<string, unknown> }
export interface EventPage { items: RunEvent[]; next_after?: number | null }
export interface RunMetrics { run_id: string; completed_at: string; mean_wait_minutes: number; p90_wait_minutes: number; missed_first_boarding_ratio: number; passenger_wait_minutes: number; overloaded_trip_count: number; mean_headway_minutes: number; p95_headway_minutes: number; bus_hours: number; decision_rejection_count: number }
export interface ComparisonCreate { run_ids: string[] }
export interface Comparison { run_mode?: 'manual' | 'automatic'; id: string; scenario_id: string; seed: number; manifest_hash: string; comparable: boolean; runs: RunMetrics[]; warning?: string | null }

export type ExperimentCreate = Pick<RunCreate, 'scenario_id' | 'seed' | 'overrides'>
export interface ExperimentRun { run_id: string; policy: Policy; status: RunStatus; simulation_seconds: number; duration_seconds: number }
export interface ExperimentGroup {
  id: string
  inputs: ExperimentCreate
  manifest_hash: string
  status: 'created' | 'running' | 'completed' | 'failed'
  runs: ExperimentRun[]
  comparison: Comparison | null
}

export interface WorkspaceIdentity { username: string; role: 'dispatcher' | 'driver' }
export interface PeerPosition { vehicle_id: string; position: Position; position_quality: Confidence }
export interface DriverView {
  vehicle_id: string
  run_id: string | null
  status: RunStatus | null
  route_id: string | null
  vehicle: VehicleState | null
  peers: PeerPosition[]
  commands: DriverCommand[]
}
