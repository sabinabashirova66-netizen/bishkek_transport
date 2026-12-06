"""A1 network, scenario routing, observations and simulation storage."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "networks",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("attribution", sa.Text, nullable=False),
    )
    op.create_table(
        "stops",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("network_id", sa.String(80), sa.ForeignKey("networks.id"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("longitude", sa.Float, nullable=False),
        sa.Column("latitude", sa.Float, nullable=False),
        sa.Column("provenance", sa.String(40), nullable=False),
        sa.CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_stops_longitude"),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_stops_latitude"),
        sa.CheckConstraint("provenance IN ('verified', 'scenario')", name="ck_stops_provenance"),
    )
    op.create_table(
        "routes",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("network_id", sa.String(80), sa.ForeignKey("networks.id"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("provenance", sa.String(40), nullable=False),
        sa.CheckConstraint("provenance IN ('verified', 'scenario')", name="ck_routes_provenance"),
    )
    op.create_table(
        "directions",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("route_id", sa.String(80), sa.ForeignKey("routes.id"), nullable=False),
        sa.Column("geometry", sa.JSON, nullable=True),
    )
    op.create_table(
        "route_stops",
        sa.Column("direction_id", sa.String(80), sa.ForeignKey("directions.id"), primary_key=True),
        sa.Column("sequence", sa.Integer, primary_key=True),
        sa.Column("stop_id", sa.String(80), sa.ForeignKey("stops.id"), nullable=False),
        sa.CheckConstraint("sequence >= 0", name="ck_route_stops_sequence"),
    )
    op.create_table(
        "road_segments",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("network_id", sa.String(80), sa.ForeignKey("networks.id"), nullable=False),
        sa.Column("geometry", sa.JSON, nullable=False),
        sa.Column("provenance", sa.String(40), nullable=False),
        sa.Column("constraints", sa.JSON, nullable=False),
        sa.CheckConstraint("provenance IN ('verified', 'scenario')", name="ck_road_segments_provenance"),
    )
    op.create_table(
        "approved_turnbacks",
        sa.Column("direction_id", sa.String(80), sa.ForeignKey("directions.id"), primary_key=True),
        sa.Column("stop_id", sa.String(80), sa.ForeignKey("stops.id"), primary_key=True),
        sa.Column("constraints", sa.JSON, nullable=False),
    )
    with op.batch_alter_table("scenarios") as batch:
        batch.add_column(sa.Column("route_id", sa.String(80), nullable=True))
        batch.create_foreign_key("fk_scenarios_route_id_routes", "routes", ["route_id"], ["id"])
    op.create_table(
        "runs",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("scenario_id", sa.String(80), sa.ForeignKey("scenarios.id"), nullable=False),
        sa.Column("policy", sa.String(40), nullable=False),
        sa.Column("seed", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("simulation_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("model_version", sa.String(80), nullable=False),
        sa.Column("config_version", sa.String(80), nullable=False),
        sa.Column("manifest_hash", sa.String(80), nullable=True),
        sa.Column("parameters", sa.JSON, nullable=False),
        sa.Column("speed", sa.Float, nullable=False),
        sa.CheckConstraint("policy IN ('FIXED', 'HEADWAY', 'CAPACITY_AWARE')", name="ck_runs_policy"),
        sa.CheckConstraint("status IN ('created', 'running', 'paused', 'completed', 'failed')", name="ck_runs_status"),
        sa.CheckConstraint("speed > 0", name="ck_runs_speed"),
    )
    op.create_table(
        "vehicles",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("run_id", sa.String(80), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("capacity", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("readiness", sa.String(40), nullable=False),
        sa.Column("depot", sa.String(200), nullable=True),
        sa.Column("constraints", sa.JSON, nullable=False),
        sa.CheckConstraint("capacity > 0", name="ck_vehicles_capacity"),
    )
    op.create_table(
        "trips",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("run_id", sa.String(80), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("vehicle_id", sa.String(80), sa.ForeignKey("vehicles.id"), nullable=False),
        sa.Column("direction_id", sa.String(80), sa.ForeignKey("directions.id"), nullable=False),
        sa.Column("start_stop_id", sa.String(80), sa.ForeignKey("stops.id"), nullable=False),
        sa.Column("end_stop_id", sa.String(80), sa.ForeignKey("stops.id"), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("ends_at IS NULL OR ends_at >= starts_at", name="ck_trips_ends_at"),
    )
    op.create_table(
        "sensor_events",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("trip_id", sa.String(80), sa.ForeignKey("trips.id"), nullable=False),
        sa.Column("stop_id", sa.String(80), sa.ForeignKey("stops.id"), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("count", sa.Integer, nullable=False),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("quality", sa.String(40), nullable=False),
        sa.CheckConstraint("kind IN ('BOARD', 'ALIGHT')", name="ck_sensor_events_kind"),
        sa.CheckConstraint("count >= 0", name="ck_sensor_events_count"),
    )
    op.create_table(
        "telemetry_points",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("vehicle_id", sa.String(80), sa.ForeignKey("vehicles.id"), nullable=False),
        sa.Column("trip_id", sa.String(80), sa.ForeignKey("trips.id"), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("longitude", sa.Float, nullable=False),
        sa.Column("latitude", sa.Float, nullable=False),
        sa.Column("accuracy_m", sa.Float, nullable=True),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("quality", sa.String(40), nullable=False),
        sa.CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_telemetry_points_longitude"),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_telemetry_points_latitude"),
        sa.CheckConstraint("accuracy_m IS NULL OR accuracy_m >= 0", name="ck_telemetry_points_accuracy_m"),
    )
    op.create_table(
        "load_observations",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("trip_id", sa.String(80), sa.ForeignKey("trips.id"), nullable=False),
        sa.Column("stop_id", sa.String(80), sa.ForeignKey("stops.id"), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("load", sa.Integer, nullable=True),
        sa.Column("capacity", sa.Integer, nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("quality", sa.String(40), nullable=False),
        sa.Column("source", sa.String(80), nullable=False),
        sa.CheckConstraint("capacity > 0", name="ck_load_observations_capacity"),
        sa.CheckConstraint("load IS NULL OR load BETWEEN 0 AND capacity", name="ck_load_observations_load"),
        sa.CheckConstraint(
            "(status = 'unavailable' AND load IS NULL) OR "
            "(status IN ('measured', 'estimated') AND load IS NOT NULL)",
            name="ck_load_observations_status_availability",
        ),
    )
    op.create_table(
        "demand_estimates",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("run_id", sa.String(80), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("direction_id", sa.String(80), sa.ForeignKey("directions.id"), nullable=False),
        sa.Column("stop_id", sa.String(80), sa.ForeignKey("stops.id"), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("passengers_per_hour", sa.Float, nullable=True),
        sa.Column("lower", sa.Float, nullable=True),
        sa.Column("upper", sa.Float, nullable=True),
        sa.Column("sample_count", sa.Integer, nullable=False),
        sa.Column("basis", sa.Text, nullable=False),
        sa.Column("confidence", sa.String(40), nullable=False),
        sa.Column("censored", sa.Boolean, nullable=False),
        sa.CheckConstraint("window_end > window_start", name="ck_demand_estimates_window_end"),
        sa.CheckConstraint("sample_count >= 0", name="ck_demand_estimates_sample_count"),
        sa.CheckConstraint("passengers_per_hour >= 0", name="ck_demand_estimates_passengers_per_hour"),
        sa.CheckConstraint("lower >= 0", name="ck_demand_estimates_lower"),
        sa.CheckConstraint("upper >= lower", name="ck_demand_estimates_upper"),
        sa.CheckConstraint("lower <= passengers_per_hour", name="ck_demand_estimates_lower_contains_value"),
        sa.CheckConstraint("upper >= passengers_per_hour", name="ck_demand_estimates_upper_contains_value"),
    )
    op.create_table(
        "alerts",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("run_id", sa.String(80), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("severity", sa.String(40), nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("evidence_ids", sa.JSON, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "recommendations",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("run_id", sa.String(80), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("evidence_ids", sa.JSON, nullable=False),
        sa.Column("forecast", sa.JSON, nullable=True),
        sa.Column("constraints", sa.JSON, nullable=False),
        sa.Column("unavailable_reason", sa.Text, nullable=True),
        sa.Column("calculation_version", sa.String(80), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "id", name="uq_recommendations_run_id_id"),
    )
    op.create_table(
        "decisions",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("run_id", sa.String(80), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("recommendation_id", sa.String(80), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("choice", sa.String(40), nullable=False),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("command", sa.JSON, nullable=True),
        sa.Column("execution_status", sa.String(40), nullable=False),
        sa.CheckConstraint("choice IN ('accept', 'reject')", name="ck_decisions_choice"),
        sa.CheckConstraint("execution_status IN ('not_applicable', 'pending', 'applied', 'failed')", name="ck_decisions_execution_status"),
        sa.UniqueConstraint("run_id", "idempotency_key", name="uq_decisions_run_id_idempotency_key"),
        sa.UniqueConstraint("recommendation_id", name="uq_decisions_recommendation_id"),
        sa.ForeignKeyConstraint(
            ["run_id", "recommendation_id"], ["recommendations.run_id", "recommendations.id"]
        ),
    )
    op.create_table(
        "run_events",
        sa.Column("run_id", sa.String(80), sa.ForeignKey("runs.id"), primary_key=True),
        sa.Column("sequence", sa.BigInteger, primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.CheckConstraint("sequence > 0", name="ck_run_events_sequence"),
    )
    op.create_table(
        "run_metrics",
        sa.Column("run_id", sa.String(80), sa.ForeignKey("runs.id"), primary_key=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mean_wait_minutes", sa.Float, nullable=False),
        sa.Column("p90_wait_minutes", sa.Float, nullable=False),
        sa.Column("missed_first_boarding_ratio", sa.Float, nullable=False),
        sa.Column("passenger_wait_minutes", sa.Float, nullable=False),
        sa.Column("overloaded_trip_count", sa.Integer, nullable=False),
        sa.Column("mean_headway_minutes", sa.Float, nullable=False),
        sa.Column("p95_headway_minutes", sa.Float, nullable=False),
        sa.Column("bus_hours", sa.Float, nullable=False),
        sa.Column("decision_rejection_count", sa.Integer, nullable=False),
        sa.CheckConstraint("missed_first_boarding_ratio BETWEEN 0 AND 1", name="ck_run_metrics_missed_first_boarding_ratio"),
    )
    op.create_table(
        "comparisons",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("scenario_id", sa.String(80), sa.ForeignKey("scenarios.id"), nullable=False),
        sa.Column("seed", sa.BigInteger, nullable=False),
        sa.Column("manifest_hash", sa.String(80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "comparison_runs",
        sa.Column("comparison_id", sa.String(80), sa.ForeignKey("comparisons.id"), primary_key=True),
        sa.Column("run_id", sa.String(80), sa.ForeignKey("run_metrics.run_id"), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("comparison_runs")
    op.drop_table("comparisons")
    op.drop_table("run_metrics")
    op.drop_table("run_events")
    op.drop_table("decisions")
    op.drop_table("recommendations")
    op.drop_table("alerts")
    op.drop_table("demand_estimates")
    op.drop_table("load_observations")
    op.drop_table("telemetry_points")
    op.drop_table("sensor_events")
    op.drop_table("trips")
    op.drop_table("vehicles")
    op.drop_table("runs")
    with op.batch_alter_table("scenarios") as batch:
        batch.drop_constraint("fk_scenarios_route_id_routes", type_="foreignkey")
        batch.drop_column("route_id")
    op.drop_table("approved_turnbacks")
    op.drop_table("road_segments")
    op.drop_table("route_stops")
    op.drop_table("directions")
    op.drop_table("routes")
    op.drop_table("stops")
    op.drop_table("networks")
