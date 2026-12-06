from dataclasses import fields
from datetime import timedelta

import pytest

from apps.api.estimator import Estimator, GpsReading, ServedInterval, StopReading, timestamp
from apps.api.observations import Observations
from apps.api.schemas import DataValue, StopMeasurement


@pytest.fixture
def estimator() -> Estimator:
    return Estimator("outbound", ("origin", "middle", "terminal"))


def gps(second: int, trip: str, *, next_stop: str = "middle") -> GpsReading:
    return GpsReading("bus", trip, 74, 42, next_stop, second)


def visit(estimator: Estimator, second: int, trip: str, boarded: int | None, *,
          alighted: int | None = 0, stop: str = "origin", with_gps: bool = True) -> StopMeasurement:
    reading = StopReading(second, "bus", trip, stop, alighted, boarded, 10,
                          stop == "terminal", starts_empty=stop == "origin")
    item = estimator.stop(reading, gps(second, trip) if with_gps else None)
    assert item is not None
    return item


def assert_missing(value: DataValue) -> None:
    assert value.status == "unavailable"
    assert value.confidence == "insufficient_data"
    assert value.value is value.lower is value.upper is None


def test_door_balance_segment_profile_and_duplicate(estimator: Estimator) -> None:
    first = visit(estimator, 0, "first", 4)
    assert first.load_after.value == 4
    assert_missing(first.headway_minutes)
    assert estimator.stop(StopReading(0, "bus", "first", "origin", 0, 4, 10, False, True)) is None
    middle = visit(estimator, 60, "first", 3, alighted=2, stop="middle")
    assert middle.load_after.value == 5
    assert visit(estimator, 120, "first", 0, alighted=5, stop="terminal").load_after.value == 0
    second = visit(estimator, 300, "second", 6)
    assert second.headway_minutes.value == 5
    profile = estimator.segment_profile
    assert [(item.from_stop_id, item.to_stop_id) for item in profile] == [
        ("origin", "middle"), ("middle", "terminal"), ("origin", "middle"),
    ]
    assert profile[-1].load_ratio.value == 0.6
    assert profile[-1].observed_flow.value == 72
    vehicle = estimator.vehicle(gps(300, "second"), 10, 300)
    assert vehicle.load.value == 6
    assert vehicle.position is not None
    assert_missing(estimator.vehicle(gps(300, "unseen"), 10, 300).load)


@pytest.mark.parametrize(("boarded", "alighted", "field"), [
    (None, 0, "boardings"), (-1, 0, "boardings"), (11, 0, "boardings"),
    (2, -1, "alightings"), (2, 1, "alightings"), (2, None, "alightings"),
])
def test_bad_counters_break_load_chain_until_next_empty_start(
    estimator: Estimator, boarded: int | None, alighted: int | None, field: str,
) -> None:
    first = visit(estimator, 0, "first", boarded, alighted=alighted)
    assert_missing(getattr(first, field))
    assert_missing(first.load_after)
    middle = visit(estimator, 60, "first", 2, stop="middle")
    assert middle.boardings.value == 2
    assert_missing(middle.load_after)
    assert visit(estimator, 180, "second", 0).load_after.value == 0


def test_impossible_boarding_and_skipped_stop(estimator: Estimator) -> None:
    visit(estimator, 0, "first", 9)
    item = visit(estimator, 30, "first", 3, alighted=1, stop="middle")
    assert_missing(item.boardings)
    assert_missing(item.load_after)
    visit(estimator, 60, "second", 3)
    assert_missing(visit(estimator, 90, "second", 0, alighted=3, stop="terminal").load_after)


def test_gps_dropout_does_not_bridge_unknown_arrivals(estimator: Estimator) -> None:
    visit(estimator, 0, "first", 2)
    missing = visit(estimator, 120, "second", 3, with_gps=False)
    assert_missing(missing.headway_minutes)
    assert missing.load_after.value == 3
    assert_missing(visit(estimator, 240, "third", 4).headway_minutes)
    assert visit(estimator, 360, "fourth", 5).headway_minutes.value == 2
    stale = estimator.vehicle(gps(360, "fourth"), 10, 391)
    assert stale.position is None and stale.position_quality == "insufficient_data"
    assert stale.load.value == 5
    assert estimator.quality([stale], timestamp(391)) == "medium"
    assert_missing(visit(estimator, 360, "fifth", 3).headway_minutes)


def test_demand_uses_only_comparable_uncensored_history() -> None:
    history = []
    for weeks, boardings in [(1, 2), (2, 3), (3, 4)]:
        prior = timestamp(0) - timedelta(weeks=weeks)
        history.append(ServedInterval("origin", "outbound", prior, prior + timedelta(minutes=2), boardings))
    prior = timestamp(0) - timedelta(weeks=1)
    history.extend([
        ServedInterval("origin", "inbound", prior, prior + timedelta(minutes=2), 99),
        ServedInterval("origin", "outbound", prior, prior + timedelta(days=1, minutes=2), 99),
        ServedInterval("origin", "outbound", prior + timedelta(minutes=15), prior + timedelta(minutes=17), 99),
        ServedInterval("origin", "outbound", prior - timedelta(minutes=1), prior + timedelta(minutes=1), 99),
    ])
    estimator = Estimator("outbound", ("origin", "middle", "terminal"), history)
    assert estimator.capacity_alerts(timestamp(0)) == []
    value = estimator.demand(timestamp(0))[0].passengers_per_hour
    assert (value.value, value.lower, value.upper, value.confidence) == (90, 60, 120, "medium")

    visit(estimator, 60, "first", 10)
    visit(estimator, 120, "second", 10)
    visit(estimator, 180, "third", 1)  # First clearing visit may include earlier unmet demand.
    visit(estimator, 240, "fourth", 2)
    result = estimator.demand(timestamp(240))[0]
    assert result.sample_count == 4
    assert result.passengers_per_hour.censored
    assert result.passengers_per_hour.upper == 120
    assert estimator.capacity_alerts(timestamp(240)) == []
    assert_missing(estimator.demand(timestamp(900))[0].passengers_per_hour)


def test_two_full_buses_signal_risk_without_numeric_demand(estimator: Estimator) -> None:
    for second, trip in [(60, "first"), (180, "second")]:
        assert visit(estimator, second, trip, 10).boardings.censored
    demand = estimator.demand(timestamp(180))[0]
    assert demand.sample_count == 0
    assert_missing(demand.passengers_per_hour)
    assert demand.passengers_per_hour.censored
    alert, = estimator.capacity_alerts(timestamp(180))
    assert alert.kind == "CAPACITY_RISK"
    assert alert.evidence_ids == ["first", "second"]
    assert estimator.segment_profile[-1].observed_flow.censored


def test_single_long_headway_preserves_typical_forecast(estimator: Estimator) -> None:
    for index, second in enumerate((0, 120, 240, 360, 1080)):
        last = visit(estimator, second, str(index), 2)
    assert last.headway_minutes.value == 12
    forecast = estimator.headway_forecast("origin", timestamp(1080))
    assert (forecast.value, forecast.lower, forecast.upper) == (2, 2, 12)
    assert estimator.capacity_alerts(timestamp(1080)) == []
    assert_missing(estimator.headway_forecast("origin", timestamp(1980)))


def test_observation_boundary_has_only_scalar_readings(estimator: Estimator) -> None:
    observed = Observations("run", estimator)
    observed.gps_event(0, gps(0, "first"))
    reading = StopReading(0, "bus", "first", "origin", 0, None, 10, False, True)
    observed.stop(reading)
    observed.stop(reading)
    assert observed.sequence == 3
    assert observed.page(0, 10).items[-1].payload["count"] is None
    assert {field.name for field in fields(reading)} == {
        "second", "vehicle_id", "trip_id", "stop_id", "alighted", "boarded",
        "capacity", "terminal", "starts_empty", "full_route",
    }
    with pytest.raises(TypeError):
        estimator.stop(reading, queue=[], passengers=[])
