from dataclasses import replace
from pathlib import Path

from apps.api.estimator import Estimator, GpsReading, StopReading, timestamp
from apps.api.observations import Observations
from apps.api.recommender import Command, Fleet, OperatingLimits, recommend
from apps.api.scenario_config import ScenarioConfig
from apps.api.schemas import Confidence, Position, VehicleState
from apps.api.simulation import Simulation

LIMITS = OperatingLimits(("first", "last"), 70, 5, 0.85, frozenset({"first"}))
FLEET = Fleet(1, ("reserve",), ())


def visits(seconds: list[int], counts: list[int | None]) -> Estimator:
    estimator = Estimator("direction", LIMITS.stops)
    for second, boarded in zip(seconds, counts):
        trip = f"trip-{second}"
        estimator.stop(
            StopReading(second, "bus", trip, "first", 0, boarded, 70, False, starts_empty=True),
            GpsReading("bus", trip, 74, 42, "last", second),
        )
    return estimator


def alternatives(estimator: Estimator, second: int, fleet: Fleet = FLEET):
    return {item.recommendation.kind: item for item in recommend(
        "run", timestamp(second), LIMITS, fleet,
        estimator.full_route_measurements, estimator.segment_profile,
    )}


def test_hold_only_for_regularity_with_a_permitted_stop() -> None:
    seconds = [0, 120, 240, 660, 750, 810]
    normal = visits(seconds, [10] * 6)
    vehicle = VehicleState(
        vehicle_id="next", trip_id="next-trip", position=Position(longitude=74, latitude=42),
        position_quality=Confidence.high, load=normal.measurements[-1].load_after,
        capacity=70, next_stop_id="first",
    )
    fleet = replace(FLEET, vehicles=(vehicle,), arrivals=(("next", timestamp(900)),))
    hold = alternatives(normal, 830, fleet)["HOLD"]
    assert hold.command is not None and hold.command.seconds == 90
    overloaded = alternatives(visits(seconds, [10, 10, 10, 10, 70, 70]), 830, fleet)
    assert overloaded["HOLD"].command is None
    assert overloaded["HOLD"].recommendation.status == "unavailable"
    assert overloaded["DISPATCH_RESERVE"].recommendation.status == "available"


def test_no_dispatch_without_reserve_and_no_short_turn_without_approval() -> None:
    estimator = visits([780, 960], [70, 70])
    options = alternatives(estimator, 970, replace(FLEET, ready=()))
    assert options["DISPATCH_RESERVE"].recommendation.status == "unavailable"
    assert options["DISPATCH_RESERVE"].command is None
    with_reserve = alternatives(estimator, 970)
    assert with_reserve["DISPATCH_RESERVE"].command is not None
    assert with_reserve["SHORT_TURN"].recommendation.status == "unavailable"
    assert with_reserve["SHORT_TURN"].command is None
    assert "нескольких окнах" in with_reserve["NO_ACTION"].recommendation.reason


def test_frequency_count_needs_clean_uncensored_segment_flow() -> None:
    seconds = [0, 120, 240, 360, 480, 600]
    clean = alternatives(visits(seconds, [20] * 6), 620)
    plan = clean["PLAN_FREQUENCY_CHANGE"].recommendation
    assert any("H_cap ≈ 5.95" in constraint and "N_req = 1" in constraint for constraint in plan.constraints)
    assert clean["PLAN_FEEDER"].recommendation.status == "available"
    for last_count in (None, 70):
        options = alternatives(visits(seconds, [20, 20, 20, 20, 20, last_count]), 620)
        plan = options["PLAN_FREQUENCY_CHANGE"].recommendation
        assert not any("N_req" in constraint for constraint in plan.constraints)
        assert plan.forecast is not None and plan.forecast.headway_minutes is not None
        assert plan.forecast.headway_minutes.value is None
        assert options["PLAN_FEEDER"].recommendation.status == "unavailable"


def test_scenario_reserve_constraints_apply_before_recommendation_and_dispatch() -> None:
    config = ScenarioConfig.model_validate_json(Path("apps/api/scenario.json").read_bytes())
    stops = (("first", 74.0, 42.0), ("middle", 74.0, 42.1), ("last", 74.0, 42.2))
    approved = {"length_m": 8, "route_passable": True, "charge_percent": 90,
                "driver_available": True, "driver_shift_end_second": 8000}
    for override, message in (
        ({"length_m": 11}, "Длина"), ({"route_passable": False}, "Проходимость"),
        ({"charge_percent": 25}, "Заряд"), ({"driver_available": False}, "водителя"),
        ({"driver_shift_end_second": 100}, "смены"),
    ):
        rules = {"max_vehicle_length_m": 10, "require_route_passable": True, "require_driver": True,
                 "energy_per_cycle_percent": 10, "minimum_remaining_charge_percent": 5}
        values = {**config.model_dump(), "active_vehicles": 1, "reserve_vehicles": 1, "cycle_minutes": 30}
        accepted = ScenarioConfig.model_validate({
            **values, "reserve_constraints": {**rules, "vehicles": {"bus-02": approved}},
        })
        rejected = ScenarioConfig.model_validate({
            **values, "reserve_constraints": {**rules, "vehicles": {"bus-02": {**approved, **override}}},
        })
        sim = Simulation(rejected, stops, 23, Observations("run"))
        assert not sim.ready_reserves()
        assert message in (sim.reserve_unavailable_reason() or "")
        assert not sim.schedule_command(Command("DISPATCH_RESERVE", "bus-02"), lambda *_: None)
        eligible = Simulation(accepted, stops, 23, Observations("run"))
        assert eligible.ready_reserves() == ("bus-02",)
        assert eligible.dispatch_reserve()
        assert accepted.manifest_parameters() != rejected.manifest_parameters()


def test_two_commands_cannot_claim_the_same_reserve_before_departure() -> None:
    config = ScenarioConfig.model_validate_json(Path("apps/api/scenario.json").read_bytes())
    config = config.model_copy(update={"active_vehicles": 1, "reserve_vehicles": 1})
    stops = (("first", 74.0, 42.0), ("middle", 74.0, 42.1), ("last", 74.0, 42.2))
    sim = Simulation(config, stops, 23, Observations("run"))
    [vehicle] = sim.ready_reserves()
    results = []
    for actor, expected in (("first", True), ("second", False)):
        command = Command("DISPATCH_RESERVE", vehicle)
        assert sim.schedule_command(command, lambda at, ok, who=actor: results.append((who, ok))) is expected
    assert not sim.ready_reserves()
    sim.advance(1)
    assert results == [("first", True)]


def test_short_turn_and_release_keep_existing_full_trips() -> None:
    config = ScenarioConfig.model_validate_json(Path("apps/api/scenario.json").read_bytes())
    config = config.model_copy(update={"active_vehicles": 1, "cycle_minutes": 12})
    stops = (("first", 74.0, 42.0), ("middle", 74.0, 42.1), ("last", 74.0, 42.2))
    observed = Observations("run", Estimator("direction", tuple(stop[0] for stop in stops)))
    sim = Simulation(config, stops, 23, observed)
    results = []
    assert sim.schedule_command(Command("SHORT_TURN", "bus-02", "middle", seconds=30),
                                lambda at, success: results.append((at, success)))
    assert not sim.dispatch_reserve()
    assert observed.measurements == []
    sim.advance(700)
    assert results == [(1, True)]
    assert sim.ready_reserves() == ("bus-02",)
    assert {item.stop_id for item in observed.measurements if item.vehicle_id == "bus-02"} == {"first", "middle"}
    assert {item.stop_id for item in observed.estimator.full_route_measurements} == {"first", "middle", "last"}


def test_hold_delays_only_departure_from_the_target_stop() -> None:
    config = ScenarioConfig.model_validate_json(Path("apps/api/scenario.json").read_bytes())
    config = config.model_copy(update={"active_vehicles": 1, "cycle_minutes": 12})
    stops = (("first", 74.0, 42.0), ("middle", 74.0, 42.1), ("last", 74.0, 42.2))
    observed, reference = Observations("hold"), Observations("baseline")
    sim, baseline = Simulation(config, stops, 23, observed), Simulation(config, stops, 23, reference)
    for engine in (sim, baseline):
        engine.advance(10)
    before = observed.measurements
    results = []
    hold = Command("HOLD", "bus-01", "middle", "bus-01-trip-1", 90)
    assert sim.schedule_command(hold, lambda at, success: results.append((at, success)))
    assert not sim.schedule_command(hold, lambda at, success: results.append((at, success)))
    assert observed.measurements == before and not results

    for engine in (sim, baseline):
        engine.advance(700)
    actual, original = observed.measurements[:3], reference.measurements[:3]
    assert actual[:2] == original[:2]
    assert results == [(int((actual[1].arrival_at - timestamp(0)).total_seconds()), True)]
    # Travel delay may vary across traffic windows, but the held bus leaves 90 seconds later.
    assert actual[2].arrival_at > original[2].arrival_at
