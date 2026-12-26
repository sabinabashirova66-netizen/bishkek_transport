from pathlib import Path

import pytest
from pydantic import ValidationError

from apps.api.cabin_wave import is_transient_wave
from apps.api.estimator import Estimator, GpsReading, StopReading, timestamp
from apps.api.observations import Observations
from apps.api.peak_eta import arrives_before_peak_end, eta_to_stop_seconds
from apps.api.recommender import Command, Fleet, OperatingLimits, recommend
from apps.api.scenario_config import ScenarioConfig
from apps.api.schemas import RoadDelay
from apps.api.simulation import Simulation
from apps.api.transfer_rules import donor_block, has_capacity_risk, has_donor_overload

BASE_SCENARIO = Path("apps/api/scenario.json")


def _stops(names: tuple[str, ...]) -> tuple[tuple[str, float, float], ...]:
    return tuple((name, 74.0 + index * 0.01, 42.8) for index, name in enumerate(names))


def _config(**updates: object) -> ScenarioConfig:
    base = ScenarioConfig.model_validate_json(BASE_SCENARIO.read_bytes()).model_dump()
    base.update({
        "route_id": "31u",
        "capacity": 35,
        "demand_passengers_per_hour": 1,
        "cycle_minutes": 6,
        "active_vehicles": 3,
        "reserve_vehicles": 0,
        "traffic_jitter_seconds": 0,
        "alternating_delay_seconds": 0,
    })
    base.update(updates)
    return ScenarioConfig.model_validate(base)


def _advance_lines(source: Simulation, destination: Simulation, target: int) -> None:
    while source.second < target:
        boundary = min(target, source.next_event, destination.next_event)
        source.advance(boundary - source.second)
        destination.advance(boundary - destination.second)


def _record_trip(
    estimator: Estimator, trip: str, capacity: int, events: list[tuple[int, str, int, int, bool]],
) -> None:
    for idx, (sec, stop, alighted, boarded, terminal) in enumerate(events):
        next_stop = events[idx + 1][1] if idx + 1 < len(events) else None
        estimator.stop(
            StopReading(sec, "bus-01", trip, stop, alighted, boarded, capacity, terminal, starts_empty=(idx == 0)),
            GpsReading("bus-01", trip, 74.0, 42.8, next_stop, sec),
        )


def test_legacy_config_manifest_unchanged_and_smart_fields_validated() -> None:
    legacy = ScenarioConfig.model_validate_json(BASE_SCENARIO.read_bytes())
    manifest = legacy.manifest_parameters()
    assert "peak_end_second" not in manifest
    assert "cabin_wave_drop_ratio" not in manifest

    smart = _config(
        peak_end_second=3600,
        cabin_wave_drop_ratio=0.35,
        transfer={
            "destination_route_id": "32u",
            "stop_id": "transfer",
            "minimum_source_vehicles": 2,
            "destination_vehicles": 2,
            "destination_cycle_minutes": 16,
            "destination_demand": 480,
            "max_donor_headway_seconds": 300,
            "max_donor_load_ratio": 0.75,
            "return_after_normal_trips": 2,
            "return_on_donor_overload": True,
            "destination_reserve_vehicles": 0,
        },
    )
    assert smart.peak_end_second == 3600
    assert smart.cabin_wave_drop_ratio == 0.35
    assert smart.transfer is not None and smart.transfer.return_after_normal_trips == 2

    invalid_cases: list[dict[str, object]] = [
        {"peak_end_second": 0},
        {"peak_end_second": 7201},
        {"cabin_wave_drop_ratio": 0.0},
        {"cabin_wave_drop_ratio": 1.2},
        {
            "transfer": {
                "destination_route_id": "32u", "minimum_source_vehicles": 2, "destination_vehicles": 2,
                "destination_cycle_minutes": 10, "destination_demand": 200, "max_donor_headway_seconds": 0,
            },
        },
        {
            "transfer": {
                "destination_route_id": "32u", "minimum_source_vehicles": 2, "destination_vehicles": 2,
                "destination_cycle_minutes": 10, "destination_demand": 200, "max_donor_load_ratio": 1.5,
            },
        },
        {
            "transfer": {
                "destination_route_id": "32u", "minimum_source_vehicles": 2, "destination_vehicles": 2,
                "destination_cycle_minutes": 10, "destination_demand": 200, "return_after_normal_trips": 0,
            },
        },
        {
            "transfer": {
                "destination_route_id": "32u", "minimum_source_vehicles": 2, "destination_vehicles": 2,
                "destination_cycle_minutes": 10, "destination_demand": 200, "destination_reserve_vehicles": -1,
            },
        },
    ]
    for patch in invalid_cases:
        with pytest.raises(ValidationError):
            _config(**patch)


def test_cabin_wave_suppresses_reserve_only_without_upstream_overload() -> None:
    stops = ("s0", "s1", "market", "end")
    clean_obs = Observations("run", Estimator("dir", stops))
    _record_trip(clean_obs.estimator, "t1", 35, [
        (700, "s0", 0, 15, False), (760, "s1", 0, 20, False), (820, "market", 25, 0, False), (860, "end", 10, 0, True),
    ])
    _record_trip(clean_obs.estimator, "t2", 35, [
        (800, "s0", 0, 18, False), (850, "s1", 0, 17, False), (890, "market", 23, 0, False),
    ])
    clean_sim = Simulation(_config(cabin_wave_drop_ratio=0.35, reserve_vehicles=1), _stops(stops), 42, clean_obs)
    clean_sim.second = 900
    assert is_transient_wave(clean_sim, "s1")

    limits = OperatingLimits(stops, 35, 12, 0.85, cabin_wave_drop_ratio=0.35)
    fleet = Fleet(2, ("bus-03",), ())
    clean_options = {
        opt.recommendation.kind: opt
        for opt in recommend("run", timestamp(900), limits, fleet,
                             clean_obs.estimator.full_route_measurements, clean_obs.estimator.segment_profile)
    }
    assert clean_options["DISPATCH_RESERVE"].recommendation.status == "unavailable"
    assert clean_options["DISPATCH_RESERVE"].command is None
    assert "Волна салона" in (clean_options["DISPATCH_RESERVE"].recommendation.unavailable_reason or "")

    # Upstream stop s0 already hit >= 90% load (32 / 35) -> preserve DISPATCH_RESERVE
    upstream_obs = Observations("run", Estimator("dir", stops))
    _record_trip(upstream_obs.estimator, "t1", 35, [
        (700, "s0", 0, 32, False), (760, "s1", 0, 3, False), (820, "market", 25, 0, False),
    ])
    _record_trip(upstream_obs.estimator, "t2", 35, [
        (800, "s0", 0, 20, False), (850, "s1", 0, 15, False), (890, "market", 25, 0, False),
    ])
    upstream_sim = Simulation(_config(cabin_wave_drop_ratio=0.35, reserve_vehicles=1), _stops(stops), 42, upstream_obs)
    upstream_sim.second = 900
    assert not is_transient_wave(upstream_sim, "s1")

    kept_options = {
        opt.recommendation.kind: opt
        for opt in recommend("run", timestamp(900), limits, fleet,
                             upstream_obs.estimator.full_route_measurements, upstream_obs.estimator.segment_profile)
    }
    assert kept_options["DISPATCH_RESERVE"].recommendation.status == "available"
    assert kept_options["DISPATCH_RESERVE"].command is not None


def test_peak_eta_calculator_rejects_late_reserve_dispatch() -> None:
    stops = ("s0", "s1", "s2", "end")
    obs = Observations("run", Estimator("dir", stops))
    sim = Simulation(_config(cycle_minutes=12, reserve_vehicles=1, active_vehicles=2, peak_end_second=1050),
                     _stops(stops), 42, obs)
    sim.second = 900
    # leg_seconds = 720 // (2 * 3) = 120s, default dwell = 5s -> 2 legs = 250s
    eta = eta_to_stop_seconds(sim, 0, 2)
    assert eta == 250
    assert not arrives_before_peak_end(900, eta, 1050)
    assert arrives_before_peak_end(900, eta, 1200)
    assert arrives_before_peak_end(900, eta, None)

    _record_trip(obs.estimator, "t1", 35, [(700, "s0", 0, 10, False), (740, "s1", 0, 10, False), (780, "s2", 0, 15, False)])
    _record_trip(obs.estimator, "t2", 35, [(800, "s0", 0, 10, False), (840, "s1", 0, 10, False), (880, "s2", 0, 15, False)])
    fleet = Fleet(2, ("bus-03",), ())
    late_limits = OperatingLimits(stops, 35, 12, 0.85, peak_end_second=1050)
    late_opts = {
        opt.recommendation.kind: opt
        for opt in recommend(
            "run", timestamp(900), late_limits, fleet,
            obs.estimator.full_route_measurements, obs.estimator.segment_profile,
            road_delays=[RoadDelay(from_stop_id="s0", to_stop_id="s1", base_seconds=120, extra_seconds=30)],
        )
    }
    assert late_opts["DISPATCH_RESERVE"].recommendation.status == "unavailable"
    assert late_opts["DISPATCH_RESERVE"].command is None
    assert "спада пика" in (late_opts["DISPATCH_RESERVE"].recommendation.unavailable_reason or "")

    ok_limits = OperatingLimits(stops, 35, 12, 0.85, peak_end_second=1500)
    ok_opts = {
        opt.recommendation.kind: opt
        for opt in recommend("run", timestamp(900), ok_limits, fleet,
                             obs.estimator.full_route_measurements, obs.estimator.segment_profile)
    }
    assert ok_opts["DISPATCH_RESERVE"].recommendation.status == "available"
    assert ok_opts["DISPATCH_RESERVE"].command is not None


def test_transfer_rules_protect_donor_by_headway_load_and_capacity_risk() -> None:
    stops = ("first", "middle", "transfer")
    obs = Observations("run", Estimator("31u", stops))
    donor = Simulation(_config(cycle_minutes=12, active_vehicles=3), _stops(stops), 42, obs)
    donor.advance(10)
    bus = donor.bus("bus-01")
    assert bus is not None and bus.trip is not None

    headway_reason = donor_block(donor, bus, bus.trip, {"minimum_source_vehicles": 1, "max_donor_headway_seconds": 300})
    assert headway_reason is not None and "интервал" in headway_reason
    assert donor_block(donor, bus, bus.trip, {"minimum_source_vehicles": 1, "max_donor_headway_seconds": 400}) is None

    obs.estimator.stop(
        StopReading(10, "bus-99", "obs-trip", "first", 0, 28, 35, False, starts_empty=True),
        GpsReading("bus-99", "obs-trip", 74.0, 42.8, "middle", 10),
    )
    load_reason = donor_block(donor, bus, bus.trip, {"minimum_source_vehicles": 1, "max_donor_load_ratio": 0.75})
    assert load_reason is not None and "загрузка" in load_reason

    busy_obs = Observations("run", Estimator("31u", stops))
    busy_donor = Simulation(_config(cycle_minutes=6, active_vehicles=3, capacity=4, demand_passengers_per_hour=2500),
                            _stops(stops), 42, busy_obs)
    busy_donor.advance(260)
    active_bus = next(b for b in busy_donor._buses if not b.removed and b.trip is not None)
    assert has_capacity_risk(busy_donor)
    risk_reason = donor_block(busy_donor, active_bus, active_bus.trip, {"minimum_source_vehicles": 1})
    assert risk_reason is not None and "CAPACITY_RISK" in risk_reason


def test_transferred_bus_auto_returns_after_normal_trips() -> None:
    src_stops = ("first", "middle", "transfer")
    dst_stops = ("transfer", "other", "last")
    source = Simulation(
        _config(
            route_id="31u", cycle_minutes=6, active_vehicles=3, demand_passengers_per_hour=1,
            transfer={
                "destination_route_id": "32u", "stop_id": "transfer", "minimum_source_vehicles": 1,
                "destination_vehicles": 2, "destination_cycle_minutes": 6, "destination_demand": 1,
                "return_after_normal_trips": 2,
            },
        ),
        _stops(src_stops), 42, Observations("run", Estimator("31u", src_stops)),
    )
    destination = Simulation(
        _config(route_id="32u", cycle_minutes=6, active_vehicles=2, demand_passengers_per_hour=1),
        _stops(dst_stops), 43, Observations("run", Estimator("32u", dst_stops)), vehicle_prefix="bus-32",
    )

    _advance_lines(source, destination, 10)
    bus = source.bus("bus-01")
    assert bus is not None and bus.trip is not None
    assert source.schedule_transfer(
        Command("TRANSFER", bus.id, "transfer", bus.trip, 0, "31u", "32u"),
        lambda *_: None, destination=destination, minimum=1,
    )
    _advance_lines(source, destination, 210)
    moved = destination.bus("bus-01")
    assert moved is not None and moved.origin_route == "31u"
    assert (source.active_count(), destination.active_count()) == (2, 3)

    _advance_lines(source, destination, 1200)
    assert destination.bus("bus-01") is None
    returned = source.bus("bus-01")
    assert returned is not None and returned.origin_route is None and returned.normal_trips_after_transfer == 0
    assert (source.active_count(), destination.active_count()) == (3, 2)


def test_transferred_bus_auto_returns_on_donor_overload() -> None:
    src_stops = ("first", "middle", "transfer")
    dst_stops = ("transfer", "other", "last")
    src_obs = Observations("run", Estimator("31u", src_stops))
    source = Simulation(
        _config(
            route_id="31u", cycle_minutes=6, active_vehicles=3, demand_passengers_per_hour=1,
            transfer={
                "destination_route_id": "32u", "stop_id": "transfer", "minimum_source_vehicles": 1,
                "destination_vehicles": 2, "destination_cycle_minutes": 6, "destination_demand": 1,
                "return_on_donor_overload": True,
            },
        ),
        _stops(src_stops), 42, src_obs,
    )
    destination = Simulation(
        _config(route_id="32u", cycle_minutes=6, active_vehicles=2, demand_passengers_per_hour=1),
        _stops(dst_stops), 43, Observations("run", Estimator("32u", dst_stops)), vehicle_prefix="bus-32",
    )

    _advance_lines(source, destination, 10)
    bus = source.bus("bus-01")
    assert bus is not None and bus.trip is not None
    assert source.schedule_transfer(
        Command("TRANSFER", bus.id, "transfer", bus.trip, 0, "31u", "32u"),
        lambda *_: None, destination=destination, minimum=1,
    )
    _advance_lines(source, destination, 350)
    assert destination.bus("bus-01") is not None

    src_obs.estimator.stop(
        StopReading(source.second, "bus-02", "overload-trip", "first", 0, 34, 35, False, starts_empty=True),
        GpsReading("bus-02", "overload-trip", 74.0, 42.8, "middle", source.second),
    )
    assert has_donor_overload(source)

    _advance_lines(source, destination, 450)
    assert destination.bus("bus-01") is None
    returned = source.bus("bus-01")
    assert returned is not None and returned.origin_route is None


def test_schedule_return_transfer_manually() -> None:
    src_stops = ("first", "middle", "transfer")
    dst_stops = ("transfer", "other", "last")
    source = Simulation(
        _config(route_id="31u", cycle_minutes=6, active_vehicles=3, demand_passengers_per_hour=1),
        _stops(src_stops), 42, Observations("run", Estimator("31u", src_stops)),
    )
    destination = Simulation(
        _config(route_id="32u", cycle_minutes=6, active_vehicles=2, demand_passengers_per_hour=1),
        _stops(dst_stops), 43, Observations("run", Estimator("32u", dst_stops)), vehicle_prefix="bus-32",
    )

    _advance_lines(source, destination, 10)
    bus = source.bus("bus-01")
    assert bus is not None and bus.trip is not None
    assert source.schedule_transfer(
        Command("TRANSFER", bus.id, "transfer", bus.trip, 0, "31u", "32u"),
        lambda *_: None, destination=destination, minimum=1,
    )
    _advance_lines(source, destination, 210)
    moved = destination.bus("bus-01")
    assert moved is not None and moved.origin_route == "31u"
    assert not destination.schedule_return_transfer("bus-32-01", source, lambda *_: None)

    callbacks: list[bool] = []
    assert destination.schedule_return_transfer(moved, source, lambda _sec, ok: callbacks.append(ok))
    _advance_lines(source, destination, 450)

    assert callbacks == [True]
    assert destination.bus("bus-01") is None
    returned = source.bus("bus-01")
    assert returned is not None and returned.origin_route is None
    assert (source.active_count(), destination.active_count()) == (3, 2)
