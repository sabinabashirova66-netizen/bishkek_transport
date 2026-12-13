from dataclasses import replace

import pytest

from apps.api.fares import FareTapEvent, FareTrip, tap


def event(kind, stop, second, session="one"):
    return FareTapEvent(f"{session}-{kind}", session, "trip", "bus", stop, second, kind)


def test_duplicate_taps_and_trip_cleanup():
    trip = FareTrip("trip", "bus", ("a", "b"), 1, False)
    entry = event("ENTRY", "a", 10)
    assert trip.collect("a", 10, [entry, entry], None).fare_entries == 1
    leave = event("EXIT", "b", 20)
    result = trip.collect("b", 20, [leave, leave], None)
    assert result.fare_exits == 1 and result.coverage == "complete"
    assert not trip.active and not trip.seen


def test_missing_exit_does_not_become_a_measured_zero():
    trip = FareTrip("trip", "bus", ("a", "b"), 1, False)
    trip.collect("a", 10, [event("ENTRY", "a", 10)], None)
    result = trip.collect("b", 20, [], None)
    assert result.coverage == "unavailable" and result.agreement == "conflict"
    assert result.fare_exits is None


def test_partial_exit_without_entry_is_only_a_lower_bound():
    trip = FareTrip("trip", "bus", ("a", "b"), 1, True)
    trip.collect("a", 10, [], None)
    result = trip.collect("b", 20, [event("EXIT", "b", 20)], None)
    assert result.fare_exits == 1 and result.coverage == "partial"


def test_capacity_and_exit_before_entry():
    for batch in ([event("ENTRY", "a", 1), event("ENTRY", "a", 1, "two")], [event("EXIT", "a", 1)]):
        trip = FareTrip("trip", "bus", ("a", "b"), 1, False)
        assert trip.collect("a", 1, batch, None).coverage == "unavailable"


@pytest.mark.parametrize("field,value", [("stop_id", "x"), ("second", -1), ("trip_id", "other")])
def test_reject_foreign_events(field, value):
    trip = FareTrip("trip", "bus", ("a", "b"), 1, False)
    with pytest.raises(ValueError):
        trip.collect("a", 1, [replace(event("ENTRY", "a", 1), **{field: value})], None)


def test_seeded_taps_and_scoped_sessions():
    first = tap(42, 1, "ENTRY", 0, "t1", "b", "a", 0)
    other = tap(42, 1, "ENTRY", 0, "t2", "b", "a", 0)
    assert first and other and first.session != other.session
    assert tap(42, 1, "EXIT", 1, "t1", "b", "z", 1) is None
    assert first == tap(42, 1, "ENTRY", 0, "t1", "b", "a", 0)
