"""Relational domain for the network, observations and simulation runs."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON, BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey,
    ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from apps.api.database import Base


class UtcDateTime(TypeDecorator[datetime]):
    """Store UTC and restore its offset on backends that return naive timestamps."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("Требуется дата и время с часовым поясом")
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class NetworkRecord(Base):
    __tablename__ = "networks"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    attribution: Mapped[str] = mapped_column(Text)


class StopRecord(Base):
    __tablename__ = "stops"
    __table_args__ = (
        CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_stops_longitude"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_stops_latitude"),
        CheckConstraint("provenance IN ('verified', 'scenario')", name="ck_stops_provenance"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    network_id: Mapped[str] = mapped_column(String(80), ForeignKey("networks.id"))
    name: Mapped[str] = mapped_column(String(200))
    longitude: Mapped[float] = mapped_column(Float)
    latitude: Mapped[float] = mapped_column(Float)
    provenance: Mapped[str] = mapped_column(String(40))


class RouteRecord(Base):
    __tablename__ = "routes"
    __table_args__ = (
        CheckConstraint("provenance IN ('verified', 'scenario')", name="ck_routes_provenance"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    network_id: Mapped[str] = mapped_column(String(80), ForeignKey("networks.id"))
    name: Mapped[str] = mapped_column(String(200))
    provenance: Mapped[str] = mapped_column(String(40))


class DirectionRecord(Base):
    __tablename__ = "directions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    route_id: Mapped[str] = mapped_column(String(80), ForeignKey("routes.id"))
    geometry: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class RouteStopRecord(Base):
    __tablename__ = "route_stops"
    __table_args__ = (
        CheckConstraint("sequence >= 0", name="ck_route_stops_sequence"),
    )

    direction_id: Mapped[str] = mapped_column(String(80), ForeignKey("directions.id"), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True)
    stop_id: Mapped[str] = mapped_column(String(80), ForeignKey("stops.id"))


class RoadSegmentRecord(Base):
    __tablename__ = "road_segments"
    __table_args__ = (
        CheckConstraint("provenance IN ('verified', 'scenario')", name="ck_road_segments_provenance"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    network_id: Mapped[str] = mapped_column(String(80), ForeignKey("networks.id"))
    geometry: Mapped[dict[str, Any]] = mapped_column(JSON)
    provenance: Mapped[str] = mapped_column(String(40))
    constraints: Mapped[dict[str, Any]] = mapped_column(JSON)


class ApprovedTurnbackRecord(Base):
    __tablename__ = "approved_turnbacks"

    direction_id: Mapped[str] = mapped_column(String(80), ForeignKey("directions.id"), primary_key=True)
    stop_id: Mapped[str] = mapped_column(String(80), ForeignKey("stops.id"), primary_key=True)
    constraints: Mapped[dict[str, Any]] = mapped_column(JSON)


class ScenarioRecord(Base):
    __tablename__ = "scenarios"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(500))
    config: Mapped[dict[str, Any]] = mapped_column(JSON)
    route_id: Mapped[str | None] = mapped_column(
        String(80), ForeignKey("routes.id", name="fk_scenarios_route_id_routes")
    )


class RunRecord(Base):
    experiment_group_id: Mapped[str | None] = mapped_column(String(80), index=True)
    demand_estimates: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    run_mode: Mapped[str] = mapped_column(String(16), server_default="manual")
    executed_policy: Mapped[str | None] = mapped_column(String(32))
    __tablename__ = "runs"
    __table_args__ = (
        Index("ix_runs_catalog_order", "created_at", "id"),
        CheckConstraint("policy IN ('FIXED', 'HEADWAY', 'CAPACITY_AWARE')", name="ck_runs_policy"),
        CheckConstraint("status IN ('created', 'running', 'paused', 'completed', 'failed')", name="ck_runs_status"),
        CheckConstraint("speed > 0", name="ck_runs_speed"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    scenario_id: Mapped[str] = mapped_column(String(80), ForeignKey("scenarios.id"))
    policy: Mapped[str] = mapped_column(String(40))
    seed: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())
    simulation_time: Mapped[datetime | None] = mapped_column(UtcDateTime())
    model_version: Mapped[str] = mapped_column(String(80))
    config_version: Mapped[str] = mapped_column(String(80))
    manifest_hash: Mapped[str | None] = mapped_column(String(80))
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON)
    speed: Mapped[float] = mapped_column(Float)


class VehicleRecord(Base):
    __tablename__ = "vehicles"
    __table_args__ = (
        CheckConstraint("capacity > 0", name="ck_vehicles_capacity"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("runs.id"))
    capacity: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(40))
    readiness: Mapped[str] = mapped_column(String(40))
    depot: Mapped[str | None] = mapped_column(String(200))
    constraints: Mapped[dict[str, Any]] = mapped_column(JSON)


class TripRecord(Base):
    __tablename__ = "trips"
    __table_args__ = (
        CheckConstraint("ends_at IS NULL OR ends_at >= starts_at", name="ck_trips_ends_at"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("runs.id"))
    vehicle_id: Mapped[str] = mapped_column(String(80), ForeignKey("vehicles.id"))
    direction_id: Mapped[str] = mapped_column(String(80), ForeignKey("directions.id"))
    start_stop_id: Mapped[str] = mapped_column(String(80), ForeignKey("stops.id"))
    end_stop_id: Mapped[str] = mapped_column(String(80), ForeignKey("stops.id"))
    starts_at: Mapped[datetime] = mapped_column(UtcDateTime())
    ends_at: Mapped[datetime | None] = mapped_column(UtcDateTime())


class SensorEventRecord(Base):
    __tablename__ = "sensor_events"
    __table_args__ = (
        CheckConstraint("kind IN ('BOARD', 'ALIGHT')", name="ck_sensor_events_kind"),
        CheckConstraint("count >= 0", name="ck_sensor_events_count"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    trip_id: Mapped[str] = mapped_column(String(80), ForeignKey("trips.id"))
    stop_id: Mapped[str] = mapped_column(String(80), ForeignKey("stops.id"))
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime())
    kind: Mapped[str] = mapped_column(String(40))
    count: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(80))
    quality: Mapped[str] = mapped_column(String(40))


class TelemetryPointRecord(Base):
    __tablename__ = "telemetry_points"
    __table_args__ = (
        CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_telemetry_points_longitude"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_telemetry_points_latitude"),
        CheckConstraint("accuracy_m IS NULL OR accuracy_m >= 0", name="ck_telemetry_points_accuracy_m"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    vehicle_id: Mapped[str] = mapped_column(String(80), ForeignKey("vehicles.id"))
    trip_id: Mapped[str | None] = mapped_column(String(80), ForeignKey("trips.id"))
    observed_at: Mapped[datetime] = mapped_column(UtcDateTime())
    longitude: Mapped[float] = mapped_column(Float)
    latitude: Mapped[float] = mapped_column(Float)
    accuracy_m: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(80))
    quality: Mapped[str] = mapped_column(String(40))


class LoadObservationRecord(Base):
    __tablename__ = "load_observations"
    __table_args__ = (
        CheckConstraint("capacity > 0", name="ck_load_observations_capacity"),
        CheckConstraint("load IS NULL OR load BETWEEN 0 AND capacity", name="ck_load_observations_load"),
        CheckConstraint(
            "(status = 'unavailable' AND load IS NULL) OR "
            "(status IN ('measured', 'estimated') AND load IS NOT NULL)",
            name="ck_load_observations_status_availability",
        ),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    trip_id: Mapped[str] = mapped_column(String(80), ForeignKey("trips.id"))
    stop_id: Mapped[str] = mapped_column(String(80), ForeignKey("stops.id"))
    observed_at: Mapped[datetime] = mapped_column(UtcDateTime())
    load: Mapped[int | None] = mapped_column(Integer)
    capacity: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(40))
    quality: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(80))


class DemandEstimateRecord(Base):
    __tablename__ = "demand_estimates"
    __table_args__ = (
        CheckConstraint("window_end > window_start", name="ck_demand_estimates_window_end"),
        CheckConstraint("sample_count >= 0", name="ck_demand_estimates_sample_count"),
        CheckConstraint("passengers_per_hour >= 0", name="ck_demand_estimates_passengers_per_hour"),
        CheckConstraint("lower >= 0", name="ck_demand_estimates_lower"),
        CheckConstraint("upper >= lower", name="ck_demand_estimates_upper"),
        CheckConstraint("lower <= passengers_per_hour", name="ck_demand_estimates_lower_contains_value"),
        CheckConstraint("upper >= passengers_per_hour", name="ck_demand_estimates_upper_contains_value"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("runs.id"))
    direction_id: Mapped[str] = mapped_column(String(80), ForeignKey("directions.id"))
    stop_id: Mapped[str] = mapped_column(String(80), ForeignKey("stops.id"))
    window_start: Mapped[datetime] = mapped_column(UtcDateTime())
    window_end: Mapped[datetime] = mapped_column(UtcDateTime())
    passengers_per_hour: Mapped[float | None] = mapped_column(Float)
    lower: Mapped[float | None] = mapped_column(Float)
    upper: Mapped[float | None] = mapped_column(Float)
    sample_count: Mapped[int] = mapped_column(Integer)
    basis: Mapped[str] = mapped_column(Text)
    confidence: Mapped[str] = mapped_column(String(40))
    censored: Mapped[bool] = mapped_column(Boolean)


class AlertRecord(Base):
    __tablename__ = "alerts"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("runs.id"))
    kind: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    evidence_ids: Mapped[list[str]] = mapped_column(JSON)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime())


class RecommendationRecord(Base):
    __tablename__ = "recommendations"
    __table_args__ = (
        UniqueConstraint("run_id", "id", name="uq_recommendations_run_id_id"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("runs.id"))
    kind: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text)
    evidence_ids: Mapped[list[str]] = mapped_column(JSON)
    forecast: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    constraints: Mapped[list[str]] = mapped_column(JSON)
    unavailable_reason: Mapped[str | None] = mapped_column(Text)
    calculation_version: Mapped[str] = mapped_column(String(80))
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime())


class DecisionRecord(Base):
    __tablename__ = "decisions"
    __table_args__ = (
        CheckConstraint("choice IN ('accept', 'reject')", name="ck_decisions_choice"),
        CheckConstraint("execution_status IN ('not_applicable', 'pending', 'applied', 'failed')", name="ck_decisions_execution_status"),
        UniqueConstraint("run_id", "idempotency_key", name="uq_decisions_run_id_idempotency_key"),
        UniqueConstraint("recommendation_id", name="uq_decisions_recommendation_id"),
        ForeignKeyConstraint(
            ["run_id", "recommendation_id"], ["recommendations.run_id", "recommendations.id"]
        ),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("runs.id"))
    recommendation_id: Mapped[str] = mapped_column(String(80))
    idempotency_key: Mapped[str] = mapped_column(String(200))
    choice: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(200))
    decided_at: Mapped[datetime] = mapped_column(UtcDateTime())
    command: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    execution_status: Mapped[str] = mapped_column(String(40))


class RunEventRecord(Base):
    __tablename__ = "run_events"
    __table_args__ = (
        CheckConstraint("sequence > 0", name="ck_run_events_sequence"),
    )

    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("runs.id"), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime())
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)


class RunMetricsRecord(Base):
    __tablename__ = "run_metrics"
    __table_args__ = (
        CheckConstraint("missed_first_boarding_ratio BETWEEN 0 AND 1", name="ck_run_metrics_missed_first_boarding_ratio"),
    )

    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("runs.id"), primary_key=True)
    completed_at: Mapped[datetime] = mapped_column(UtcDateTime())
    mean_wait_minutes: Mapped[float] = mapped_column(Float)
    p90_wait_minutes: Mapped[float] = mapped_column(Float)
    missed_first_boarding_ratio: Mapped[float] = mapped_column(Float)
    passenger_wait_minutes: Mapped[float] = mapped_column(Float)
    overloaded_trip_count: Mapped[int] = mapped_column(Integer)
    mean_headway_minutes: Mapped[float] = mapped_column(Float)
    p95_headway_minutes: Mapped[float] = mapped_column(Float)
    bus_hours: Mapped[float] = mapped_column(Float)
    decision_rejection_count: Mapped[int] = mapped_column(Integer)


class ComparisonRecord(Base):
    __tablename__ = "comparisons"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    scenario_id: Mapped[str] = mapped_column(String(80), ForeignKey("scenarios.id"))
    seed: Mapped[int] = mapped_column(BigInteger)
    manifest_hash: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())


class ExperimentGroupRecord(Base):
    __tablename__ = "experiment_groups"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    request_key: Mapped[str] = mapped_column(String(200), unique=True)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSON)
    run_ids: Mapped[list[str]] = mapped_column(JSON)
    comparison: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class ComparisonRunRecord(Base):
    __tablename__ = "comparison_runs"

    comparison_id: Mapped[str] = mapped_column(String(80), ForeignKey("comparisons.id"), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("run_metrics.run_id"), primary_key=True)


class WorkspaceSessionRecord(Base):
    __tablename__ = "workspace_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(32))
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime(), index=True)


class DriverAssignmentRecord(Base):
    __tablename__ = "driver_assignments"

    username: Mapped[str] = mapped_column(String(32), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(80), ForeignKey("runs.id"))
