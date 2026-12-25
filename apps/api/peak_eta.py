"""Calculate ETA to a target stop and check arrival before peak end using public telemetry."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from apps.api.schemas import RoadDelay, StopMeasurement

if TYPE_CHECKING:
    from apps.api.simulation import Simulation

DEFAULT_DWELL_SECONDS = 5


def eta_to_stop_seconds(line: Simulation, from_stop_index: int, target_stop_index: int) -> int:
    """Estimate travel + boarding time in seconds from one stop index to another."""
    return eta_to_stop_seconds_from_data(
        line.stop_ids,
        line.leg_seconds,
        line.road_delays(),
        line.observations.estimator.full_route_measurements,
        from_stop_index,
        target_stop_index,
    )


def eta_to_stop_seconds_from_data(
    stops: tuple[str, ...],
    leg_seconds: int,
    road_delays: Sequence[RoadDelay],
    measurements: Sequence[StopMeasurement],
    from_stop_index: int,
    target_stop_index: int,
) -> int:
    """Estimate ETA from public leg times, active road delays, and latest stop boarding counts."""
    if target_stop_index <= from_stop_index:
        return 0
    start = max(0, from_stop_index)
    end = min(len(stops) - 1, target_stop_index)
    if end <= start:
        return 0

    extra_by_stop = {delay.from_stop_id: delay.extra_seconds for delay in road_delays}
    latest_by_stop: dict[str, StopMeasurement] = {}
    for item in measurements:
        prev = latest_by_stop.get(item.stop_id)
        if prev is None or item.arrival_at >= prev.arrival_at:
            latest_by_stop[item.stop_id] = item

    total = 0
    for leg in range(start, end):
        stop_id = stops[leg]
        total += leg_seconds + extra_by_stop.get(stop_id, 0)
        latest = latest_by_stop.get(stop_id)
        if (
            latest is not None
            and latest.boardings.value is not None
            and latest.alightings.value is not None
        ):
            total += DEFAULT_DWELL_SECONDS + 2 * int(latest.boardings.value) + int(latest.alightings.value)
        else:
            total += DEFAULT_DWELL_SECONDS
    return total


def arrives_before_peak_end(now_second: int, eta_seconds: int, peak_end_second: int | None) -> bool:
    """Return True if peak window is unset or the vehicle arrives strictly before peak_end_second."""
    return peak_end_second is None or now_second + eta_seconds < peak_end_second
