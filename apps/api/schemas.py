"""Public API v1 DTOs. Never import simulator private state here."""

from datetime import datetime
from enum import Enum
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer

from apps.api.scenario_config import SCENARIO_ONLY, Mode, ScenarioConfig


class _SmartFieldsModel(BaseModel):
    optional_smart_fields: ClassVar[tuple[str, ...]] = ()

    @model_serializer(mode="wrap")
    def serialize_optional_smart_fields(self, handler: SerializerFunctionWrapHandler):
        # Keep legacy DTOs byte-compatible while advertising the new fields in OpenAPI.
        data = handler(self)
        for field in self.optional_smart_fields:
            if data.get(field) is None:
                data.pop(field, None)
        return data


class Policy(str, Enum):
    FIXED = "FIXED"
    HEADWAY = "HEADWAY"
    CAPACITY_AWARE = "CAPACITY_AWARE"


class RunStatus(str, Enum):
    created = "created"
    running = "running"
    paused = "paused"
    completed = "completed"
    failed = "failed"


class ValueStatus(str, Enum):
    measured = "measured"
    estimated = "estimated"
    unavailable = "unavailable"


class Confidence(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"
    insufficient_data = "insufficient_data"


class DataValue(BaseModel):
    value: float | None = None
    unit: str
    status: ValueStatus
    confidence: Confidence
    source: str | None = None
    observed_at: datetime | None = None
    lower: float | None = None
    upper: float | None = None
    censored: bool = False


class Position(BaseModel):
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)


class Stop(BaseModel):
    id: str
    name: str
    position: Position
    provenance: Literal["verified", "scenario"]


class RouteStop(BaseModel):
    stop_id: str
    sequence: int = Field(ge=0)


class Route(BaseModel):
    id: str
    name: str
    direction_id: str
    stop_sequence: list[RouteStop]
    geometry: dict[str, Any] | None = None
    provenance: Literal["verified", "scenario"]


class Network(BaseModel):
    version: str
    stops: list[Stop]
    routes: list[Route]
    road_segments: dict[str, Any] | None = None
    approved_turnbacks: list[str]
    attribution: str


class Scenario(BaseModel):
    defaults: ScenarioConfig
    id: str
    title: str
    description: str
    route_id: str
    time_zone: Literal["Asia/Bishkek"] = "Asia/Bishkek"
    config_version: str
    illustrative: bool = True
    parameter_labels: dict[str, str] = Field(default_factory=dict)


class ScenarioCatalog(BaseModel):
    items: list[Scenario]


def override_schema() -> dict[str, Any]:
    fields = ScenarioConfig.model_json_schema()["properties"]
    return {"additionalProperties": False, "properties": {
        name: {k: v for k, v in schema.items() if k != "default"}
        for name, schema in fields.items() if name not in SCENARIO_ONLY
    }}


# Preserve booleans as JSON booleans when serializing overrides.
OverrideValue = bool | int | float | str


class RunCreate(BaseModel):
    run_mode: Literal["manual"] = "manual"
    scenario_id: str
    policy: Policy
    seed: int
    overrides: dict[str, OverrideValue] = Field(default_factory=dict, json_schema_extra=override_schema())


class Run(BaseModel):
    run_mode: Literal["manual", "automatic"] = "manual"
    executed_policy: Policy | None = None
    observation_mode: Mode = "door"
    fare_miss_rate: float = Field(default=0, ge=0, le=1)
    model_config = ConfigDict(protected_namespaces=())

    id: str
    scenario_id: str
    policy: Policy
    seed: int
    status: RunStatus
    created_at: datetime
    simulation_time: datetime | None = None
    model_version: str
    config_version: str
    manifest_hash: str | None = None
    overrides: dict[str, OverrideValue] = Field(default_factory=dict, json_schema_extra=override_schema())
    speed: float = Field(default=1, gt=0)


class AdvanceRequest(BaseModel):
    simulation_seconds: int = Field(ge=1, le=3600)


class ControlRequest(BaseModel):
    action: Literal["run", "pause", "resume"]
    speed: float | None = Field(default=None, gt=0, le=100)


class VehicleState(_SmartFieldsModel):
    optional_smart_fields = ("origin_route_id",)

    vehicle_id: str
    trip_id: str | None = None
    position: Position | None = None
    position_quality: Confidence
    load: DataValue
    capacity: int = Field(gt=0)
    next_stop_id: str | None = None
    stopped_at_id: str | None = None
    departure_seconds: int | None = Field(default=None, gt=0)
    hold_departure_seconds: int | None = Field(default=None, gt=0)
    route_id: str | None = None
    origin_route_id: str | None = None


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    primary_source: Literal["door_counters", "fare", "none"]
    coverage: Literal["complete", "partial", "unavailable"]
    agreement: Literal["consistent", "conflict", "not_checked"] = "not_checked"
    fare_entries: int | None = Field(default=None, ge=0)
    fare_exits: int | None = Field(default=None, ge=0)
    reason: str | None = None


class StopMeasurement(BaseModel):
    observation: Observation | None = None
    vehicle_id: str
    trip_id: str
    stop_id: str
    arrival_at: datetime
    boardings: DataValue
    alightings: DataValue
    load_after: DataValue
    headway_minutes: DataValue


class DemandEstimate(BaseModel):
    stop_id: str
    direction_id: str
    window_start: datetime
    window_end: datetime
    passengers_per_hour: DataValue
    sample_count: int = Field(ge=0)
    basis: str


class Alert(BaseModel):
    id: str
    kind: Literal["HEADWAY_IRREGULARITY", "CAPACITY_RISK", "DATA_QUALITY"]
    severity: Literal["info", "warning", "critical"]
    message: str
    stop_id: str | None = None
    evidence_ids: list[str]


class DriverHold(BaseModel):
    id: str
    vehicle_id: str
    stop_id: str
    seconds: int = Field(gt=0)


class DriverCommandCreate(BaseModel):
    kind: Literal["HOLD", "TRANSFER", "RETURN_TRANSFER"]
    vehicle_id: str = Field(min_length=1, max_length=80)
    trip_id: str = Field(min_length=1, max_length=100)
    stop_id: str = Field(min_length=1, max_length=80)


class DriverCommand(DriverCommandCreate):
    id: str
    seconds: int
    source_route_id: str | None = None
    destination_route_id: str | None = None
    acknowledged_at: datetime | None = None
    execution_status: Literal["pending", "applied", "failed"]


class CommandAvailability(_SmartFieldsModel):
    optional_smart_fields = ("return_reason",)

    vehicle_id: str
    hold_stop_id: str | None = None
    hold_reason: str | None = None
    transfer_reason: str | None = None
    return_reason: str | None = None


class LineState(_SmartFieldsModel):
    optional_smart_fields = ("max_load_ratio", "priority_score", "donor_protected_reason")

    route_id: str
    active_vehicle_count: int
    target_headway_seconds: float | None
    measured_headway_seconds: int | None
    max_load_ratio: float | None = None
    priority_score: float | None = None
    donor_protected_reason: str | None = None


class RoadDelay(BaseModel):
    from_stop_id: str
    to_stop_id: str
    base_seconds: int = Field(gt=0)
    extra_seconds: int = Field(gt=0)


class Snapshot(BaseModel):
    run_id: str
    sequence: int = Field(ge=0)
    status: RunStatus
    simulation_time: datetime
    vehicles: list[VehicleState]
    measurements: list[StopMeasurement]
    estimates: list[DemandEstimate]
    alerts: list[Alert]
    data_quality: Confidence
    road_delays: list[RoadDelay] = Field(default_factory=list, description=(
        "Positive modeled road delays for departures at the snapshot time. "
        "Travel time is base_seconds + extra_seconds. These are scenario values, not live traffic readings."
    ))
    route_id: str | None = None
    target_headway_seconds: float | None = None
    active_vehicle_count: int | None = Field(default=None, ge=0)
    available_reserve_count: int | None = Field(default=None, ge=0)
    driver_holds: list[DriverHold] = Field(default_factory=list)
    driver_commands: list[DriverCommand] = Field(default_factory=list)
    lines: list[LineState] = Field(default_factory=list)
    command_availability: list[CommandAvailability] = Field(default_factory=list)
    transfer_stop_id: str | None = None
    transfer_destination_route_id: str | None = None


class Forecast(_SmartFieldsModel):
    optional_smart_fields = ("source_headway_minutes", "destination_headway_minutes")

    headway_minutes: DataValue | None = None
    load_ratio: DataValue | None = None
    capacity_risk: DataValue | None = None
    in_vehicle_delay_minutes: DataValue | None = None
    source_headway_minutes: DataValue | None = None
    destination_headway_minutes: DataValue | None = None


class Recommendation(BaseModel):
    id: str
    run_id: str
    kind: Literal[
        "NO_ACTION", "HOLD", "DISPATCH_RESERVE", "PLAN_FREQUENCY_CHANGE",
        "SHORT_TURN", "PLAN_FEEDER", "TRANSFER"
    ]
    status: Literal["available", "unavailable", "expired", "decided"]
    reason: str
    evidence_ids: list[str]
    forecast: Forecast | None = None
    constraints: list[str]
    unavailable_reason: str | None = None
    calculation_version: str
    expires_at: datetime


class RecommendationList(BaseModel):
    items: list[Recommendation]


class DecisionCreate(BaseModel):
    recommendation_id: str
    choice: Literal["accept", "reject"]
    reason: str | None = None
    actor: str


class Decision(BaseModel):
    id: str
    run_id: str
    recommendation_id: str
    choice: Literal["accept", "reject"]
    reason: str | None = None
    actor: str
    decided_at: datetime
    execution_status: Literal["not_applicable", "pending", "applied", "failed"]


class RunEvent(BaseModel):
    sequence: int = Field(ge=1)
    run_id: str
    occurred_at: datetime
    kind: str
    payload: dict[str, Any]


class EventPage(BaseModel):
    items: list[RunEvent]
    next_after: int | None = None


class RunMetrics(BaseModel):
    run_id: str
    completed_at: datetime
    mean_wait_minutes: float
    p90_wait_minutes: float
    missed_first_boarding_ratio: float
    passenger_wait_minutes: float
    overloaded_trip_count: int
    mean_headway_minutes: float
    p95_headway_minutes: float
    bus_hours: float
    decision_rejection_count: int


class ComparisonCreate(BaseModel):
    run_ids: list[str] = Field(min_length=2)


class Comparison(BaseModel):
    run_mode: Literal["manual", "automatic"] = "manual"
    id: str
    scenario_id: str
    seed: int
    manifest_hash: str
    comparable: bool
    runs: list[RunMetrics]
    warning: str | None = None


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ok", "unavailable"]


class ExperimentCreate(BaseModel):
    scenario_id: str
    seed: int
    overrides: dict[str, OverrideValue] = Field(default_factory=dict, json_schema_extra=override_schema())


class CatalogRun(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    scenario_id: str
    policy: Policy
    seed: int
    status: RunStatus
    run_mode: Literal["manual", "automatic"]
    created_at: datetime
    manifest_hash: str | None
    experiment_group_id: str | None


class RunPage(BaseModel):
    items: list[CatalogRun]
    next_after: str | None


class ExperimentRun(BaseModel):
    run_id: str
    policy: Policy
    status: RunStatus
    simulation_seconds: int
    duration_seconds: int


class ExperimentGroup(BaseModel):
    id: str
    inputs: ExperimentCreate
    manifest_hash: str
    status: Literal["created", "running", "completed", "failed"]
    runs: list[ExperimentRun]
    comparison: Comparison | None


class ApiError(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | None = None
