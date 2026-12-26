from datetime import UTC, datetime

import pytest

from apps.api import runs
from apps.api.estimator import timestamp
from apps.api.models import RunRecord
from apps.api.multiline_recommender import Checks, Line, transfer
from apps.api.recommender import estimate
from apps.api.route_priority import score
from apps.api.schemas import Confidence, DecisionCreate, DriverCommandCreate, StopMeasurement, VehicleState

RUN = "00000000-0000-0000-0000-000000000042"
NOW = timestamp(250)
ALLOW = Checks(lambda _vehicle, _trip: None, lambda _vehicle: None)


def measurement(second: int, trip: str, load: int, censored: bool) -> StopMeasurement:
    return StopMeasurement(
        stop_id="first-stop", vehicle_id="bus", trip_id=trip, arrival_at=timestamp(second),
        boardings=estimate(0, "passengers", "test", censored=censored),
        alightings=estimate(0, "passengers", "test"), load_after=estimate(load, "passengers", "test"),
        headway_minutes=estimate(None, "minutes", "test"),
    )


def line(route: str, deployed: int, measurements: list[StopMeasurement], load: int, headway: int) -> Line:
    vehicles = [VehicleState(vehicle_id=f"{route}-bus", trip_id=f"{route}-trip", capacity=35,
                             position_quality=Confidence.high, load=estimate(load, "passengers", "test"))]
    return Line(route, 360, deployed, vehicles, (), score(NOW, 35, measurements, "last", vehicles,
                                                          headway, 360 / deployed))


def test_transfer_forecasts_both_lines_after_repeated_overload() -> None:
    donor = line("31u", 3, [measurement(110, "low", 20, False)], 20, 95)
    target = line("32u", 2, [measurement(100, "first", 34, False), measurement(220, "second", 35, True)], 35, 155)
    option = transfer(RUN, NOW, donor, target, "shared", ALLOW)
    assert option and option.command and option.recommendation.status == "available"
    assert option.command.kind == "TRANSFER"
    assert option.command.vehicle_id == "31u-bus"
    assert option.command.destination_route_id == "32u"
    assert option.command.stop_id == "shared"
    assert option.recommendation.evidence_ids == ["second", "first"]
    forecast = option.recommendation.forecast
    assert forecast and forecast.source_headway_minutes and forecast.destination_headway_minutes
    assert forecast.source_headway_minutes.value == 3
    assert forecast.destination_headway_minutes.value == 2


@pytest.mark.parametrize(("stop", "donor_block", "peak_block", "expected"), [
    ("shared", "Защита донора", None, "Защита донора"),
    ("shared", None, "Спад пика", "Спад пика"),
    (None, None, None, "В сценарии нет согласованной точки перехода."),
])
def test_transfer_uses_contract_checks(
    stop: str | None, donor_block: str | None, peak_block: str | None, expected: str,
) -> None:
    donor = line("31u", 3, [], 20, 95)
    target = line("32u", 2, [measurement(100, "first", 35, True), measurement(220, "second", 35, True)], 35, 155)
    option = transfer(RUN, NOW, donor, target, stop, Checks(lambda *_: donor_block, lambda _: peak_block))
    assert option and option.command is None
    assert option.recommendation.status == "unavailable"
    assert option.recommendation.unavailable_reason == expected


def test_ranks_concurrent_deficits_and_requires_distinct_trips() -> None:
    first = measurement(100, "first", 35, True)
    donor = line("31u", 3, [first, measurement(220, "second", 35, True)], 35, 170)
    target = line("32u", 2, [first, measurement(220, "second", 34, False)], 34, 370)
    assert donor.priority.censored_trips == 2
    assert target.priority.censored_trips == 0
    assert donor.priority.score > target.priority.score
    assert line("32u", 2, [first], 35, 190).priority.score > line("32u", 2, [first], 34, 180).priority.score
    option = transfer(RUN, NOW, donor, target, "shared", ALLOW)
    assert option and option.recommendation.status == "unavailable"
    one_trip = line("32u", 2, [first, measurement(220, "first", 35, True)], 35, 190)
    assert transfer(RUN, NOW, donor, one_trip, "shared", ALLOW) is None


@pytest.mark.parametrize(("peak", "reserves"), [(1600, 0), (None, 1)])
def test_live_run_schedules_the_recommended_command(peak: int | None, reserves: int) -> None:
    run = runs._LiveRun(RunRecord(
        id=RUN, scenario_id="smart-test", seed=42, policy="FIXED", run_mode="manual", model_version="a6-v1",
        config_version="smart-test", created_at=datetime.now(UTC), parameters={
            "config": {
                "status": "illustrative", "version": "test", "route_id": "31u", "capacity": 4,
                "demand_passengers_per_hour": 1, "cycle_minutes": 6, "active_vehicles": 3, "reserve_vehicles": 0,
                "planning_load_ratio": 0.85, "traffic_jitter_seconds": 0, "peak_end_second": peak,
                "transfer": {
                    "destination_route_id": "32u", "stop_id": "shared", "minimum_source_vehicles": 2,
                    "destination_vehicles": 2, "destination_cycle_minutes": 6, "destination_demand": 2000,
                    "destination_reserve_vehicles": reserves,
                },
            },
            "direction_id": "31u", "geometry": None, "hold_stops": [], "turnbacks": [],
            "stops": [("first", 74.00, 42.8), ("middle", 74.01, 42.8), ("shared", 74.02, 42.8)],
            "input_hash": "test", "overrides": {},
            "destination": {
                "direction_id": "32u", "geometry": None, "hold_stops": [],
                "stops": [("shared", 74.02, 42.8), ("other", 74.03, 42.8), ("last", 74.04, 42.8)],
            },
        },
    ))
    run.advance(420)
    options = {option.kind: option for option in run.recommendations().items}
    action = options["DISPATCH_RESERVE"] if reserves else options["TRANSFER"]
    assert action.status == "available"
    decision = run.decide("test-command", DecisionCreate(recommendation_id=action.id, choice="accept", actor="dispatcher"))
    assert decision.execution_status == "pending"
    if reserves:
        assert options["TRANSFER"].unavailable_reason == "На принимающей линии есть готовый резерв."
        run.advance(1)
        assert any(v.vehicle_id == "bus-32-03" and v.route_id == "32u" and v.trip_id for v in run.vehicles())
    else:
        command = run.dispatch.driver_commands()[0]
        assert command.destination_route_id == "32u"
        command, _ = run.dispatch.acknowledge(run.simulation.second, decision.id, command.vehicle_id)
        assert command.acknowledged_at == timestamp(420)
        run.advance(400)
        moved = next(v for v in run.vehicles() if v.vehicle_id == command.vehicle_id)
        assert (moved.route_id, moved.origin_route_id) == ("32u", "31u")
        assert run.dispatch.driver_commands()[0].execution_status == "applied"

        while moved.trip_id is None:
            run.advance(60)
            moved = next(v for v in run.vehicles() if v.vehicle_id == command.vehicle_id)
        snapshot = run.snapshot()
        availability = next(item for item in snapshot.command_availability if item.vehicle_id == command.vehicle_id)
        assert availability.return_reason is None
        return_decision, created = run.send_command(DriverCommandCreate(
            kind="RETURN_TRANSFER", vehicle_id=command.vehicle_id, trip_id=moved.trip_id, stop_id="shared",
        ))
        assert created and return_decision.execution_status == "pending"
        return_cmd = run.dispatch.driver_commands()[0]
        assert (return_cmd.kind, return_cmd.source_route_id, return_cmd.destination_route_id) == (
            "RETURN_TRANSFER", "32u", "31u",
        )
        run.dispatch.acknowledge(run.simulation.second, return_decision.id, command.vehicle_id)
        run.advance(400)
        returned = next(v for v in run.vehicles() if v.vehicle_id == command.vehicle_id)
        assert (returned.route_id, returned.origin_route_id) == ("31u", None)
        assert run.dispatch.driver_commands()[0].execution_status == "applied"
