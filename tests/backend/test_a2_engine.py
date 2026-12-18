from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.api import simulation

from apps.api.observations import Observations
from apps.api.scenario_config import ScenarioConfig
from apps.api.simulation import DURATION, Simulation

STOPS = (("first", 74.0, 42.0), ("middle", 74.0, 42.1), ("last", 74.0, 42.2))


def test_conservation_capacity_order_and_replay() -> None:
    config = ScenarioConfig.model_validate_json(Path("apps/api/scenario.json").read_bytes())
    config = config.model_copy(update={"capacity": 5})
    observed = Observations("replay")
    engine = Simulation(config, STOPS, 23, observed)
    replay_observed = Observations("replay")
    replay = Simulation(config, STOPS, 23, replay_observed)

    for _ in range(DURATION // 30):
        engine.advance(30)
        queued = sum(map(len, engine._queues))
        aboard = sum(len(bus.onboard) for bus in engine._buses)
        assert queued + aboard + engine._alighted == engine._generated
        assert all(len(bus.onboard) <= config.capacity for bus in engine._buses)

    replay.advance(DURATION)
    assert engine.gps() == replay.gps()
    assert engine._manifest == replay._manifest
    assert observed.page(0, observed.sequence) == replay_observed.page(0, replay_observed.sequence)
    assert observed.measurements == replay_observed.measurements
    assert engine._generated == len(engine._manifest.demand)
    assert engine._alighted > 0
    assert any(item.trip_id.endswith("-2") for item in observed.measurements)
    assert any(item.boardings.censored for item in observed.measurements)

    loads: dict[str, float] = {}
    events = observed.page(0, observed.sequence).items
    for index, measurement in enumerate(observed.measurements):
        gps, alight, board = events[3 * index:3 * index + 3]
        assert [gps.kind, alight.kind, board.kind] == ["GPS", "ALIGHT", "BOARD"]
        assert gps.occurred_at == alight.occurred_at == board.occurred_at
        vehicle_id = measurement.vehicle_id
        remaining = loads.get(vehicle_id, 0) - alight.payload["count"]
        assert 0 <= remaining <= config.capacity
        assert 0 <= board.payload["count"] <= config.capacity - remaining
        loads[vehicle_id] = remaining + board.payload["count"]
        assert measurement.load_after.value == loads[vehicle_id]
    assert any(
        item.stop_id == "middle" and item.alightings.value and item.boardings.value
        for item in observed.measurements
    )


def test_reserve_changes_service_and_preserves_external_events() -> None:
    config = ScenarioConfig.model_validate_json(Path("apps/api/scenario.json").read_bytes())
    baseline = Simulation(config, STOPS, 23, Observations("baseline"))
    extra = Simulation(config, STOPS, 23, Observations("extra"))
    assert extra.dispatch_reserve()
    assert not extra.dispatch_reserve()
    for engine in (baseline, extra):
        engine.advance(1)
    assert baseline.gps()[-1].trip_id is None
    assert extra.gps()[-1].trip_id is not None
    assert baseline._manifest.demand == extra._manifest.demand
    assert baseline._manifest.traffic == extra._manifest.traffic
    assert baseline.manifest_hash == extra.manifest_hash
    different_seed = Simulation(config, STOPS, 24, Observations("other seed"))
    assert different_seed.manifest_hash != baseline.manifest_hash


def test_final_waits_count_each_passenger_and_only_first_capacity_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    config = ScenarioConfig.model_validate_json(Path("apps/api/scenario.json").read_bytes())
    config = config.model_copy(update={"capacity": 1, "active_vehicles": 1, "reserve_vehicles": 0, "cycle_minutes": 1})
    monkeypatch.setattr(simulation, "DURATION", DURATION - 1)
    arrivals = (0, 0, 0, DURATION - 2)
    manifest = simulation._Manifest(
        tuple(simulation._SimPassenger(second, 0, 1, index) for index, second in enumerate(arrivals)),
        ((0,),) * (DURATION // simulation.TRAFFIC_WINDOW), "fixture",
    )
    monkeypatch.setattr(simulation, "_manifest", lambda *_: manifest)
    engine = Simulation(config, (STOPS[0], STOPS[2]), 0, Observations("test"))
    completed_at = datetime.now(UTC)
    with pytest.raises(ValueError):
        engine.metrics("test", completed_at, 0)
    engine.advance(DURATION)
    metrics = engine.metrics("test", completed_at, 0)
    assert metrics.passenger_wait_minutes == pytest.approx(181 / 60)
    assert metrics.mean_wait_minutes == pytest.approx(181 / 240)
    assert metrics.p90_wait_minutes == 2
    assert metrics.missed_first_boarding_ratio == pytest.approx(2 / 3)
    assert metrics.overloaded_trip_count == 2
    assert metrics.mean_headway_minutes == metrics.p95_headway_minutes == 1


def test_reported_road_delay_matches_bus_travel_time() -> None:
    config = ScenarioConfig.model_validate_json(Path("apps/api/scenario.json").read_bytes())
    config = config.model_copy(update={
        "cycle_minutes": 48, "active_vehicles": 12, "traffic_jitter_seconds": 0,
        "alternating_delay_seconds": 135,
    })
    baseline_observed = Observations("no-delay")
    delayed_observed = Observations("road-delay")
    baseline = Simulation(config.model_copy(update={"alternating_delay_seconds": 0}), STOPS, 42, baseline_observed)
    delayed = Simulation(config, STOPS, 42, delayed_observed)

    assert delayed.road_delays() == []
    delayed.advance(240)
    [segment] = delayed.road_delays()
    assert (segment.from_stop_id, segment.to_stop_id, segment.extra_seconds) == ("first", "middle", 135)
    delayed.advance(240)
    assert delayed.road_delays() == []

    delayed.advance(1000)
    baseline.advance(1480)
    baseline_arrival = next(row for row in baseline_observed.measurements
                            if row.vehicle_id == "bus-02" and row.stop_id == "middle")
    delayed_arrival = next(row for row in delayed_observed.measurements
                           if row.vehicle_id == "bus-02" and row.stop_id == "middle")
    assert (delayed_arrival.arrival_at - baseline_arrival.arrival_at).total_seconds() == segment.extra_seconds
