"""Detect transient pre-hub cabin waves using public stop observations only."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from apps.api.estimator import timestamp
from apps.api.schemas import StopMeasurement

if TYPE_CHECKING:
    from apps.api.simulation import Simulation

HISTORY_WINDOW = timedelta(minutes=30)
FRESH_WINDOW = timedelta(minutes=15)
HIGH_LOAD_RATIO = 0.90
EPSILON = 1e-9


def is_transient_wave(line: Simulation, stop_id: str) -> bool:
    """Return True only if the next stop shows mass alighting and no upstream stop hit overload."""
    drop_ratio = line.config.cabin_wave_drop_ratio
    return is_transient_wave_measurements(
        line.stop_ids,
        line.config.capacity,
        timestamp(line.second),
        drop_ratio,
        line.observations.estimator.full_route_measurements,
        stop_id,
    )


def is_transient_wave_measurements(
    stops: tuple[str, ...],
    capacity: int,
    now: datetime,
    drop_ratio: float | None,
    measurements: list[StopMeasurement],
    stop_id: str,
) -> bool:
    """Evaluate a transient cabin wave strictly from public full-route measurements."""
    if drop_ratio is None or drop_ratio <= 0 or capacity <= 0 or stop_id not in stops:
        return False
    stop_index = stops.index(stop_id)
    if stop_index >= len(stops) - 1:
        return False
    next_stop_id = stops[stop_index + 1]
    upstream = set(stops[:stop_index])

    at_stop: dict[str, StopMeasurement] = {}
    at_next: dict[str, StopMeasurement] = {}
    for item in measurements:
        if not (now - HISTORY_WINDOW < item.arrival_at <= now):
            continue
        if item.observation is not None and item.observation.agreement == "conflict":
            continue
        load = item.load_after.value
        if item.stop_id in upstream:
            if item.boardings.censored or (load is not None and load + EPSILON >= HIGH_LOAD_RATIO * capacity):
                return False
        elif item.stop_id == stop_id and load is not None:
            at_stop[item.trip_id] = item
        elif item.stop_id == next_stop_id and load is not None:
            at_next[item.trip_id] = item

    pairs: list[tuple[StopMeasurement, StopMeasurement]] = []
    for trip_id, current in at_stop.items():
        following = at_next.get(trip_id)
        if following is not None and following.arrival_at >= current.arrival_at:
            pairs.append((current, following))
    if not pairs:
        return False
    pairs.sort(key=lambda pair: pair[1].arrival_at)
    if pairs[-1][1].arrival_at <= now - FRESH_WINDOW:
        return False

    required_drop = drop_ratio * capacity
    for current, following in pairs[-2:]:
        assert current.load_after.value is not None and following.load_after.value is not None
        if current.load_after.value - following.load_after.value + EPSILON < required_drop:
            return False
    return True
