"""Rank line deficits using observed loads, censored trips and measured headways."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from apps.api.schemas import StopMeasurement, VehicleState

FRESH = timedelta(minutes=15)
HISTORY = timedelta(minutes=30)
HIGH_LOAD = 0.90


@dataclass(frozen=True)
class Priority:
    censored_trips: int
    max_load_ratio: float | None
    headway_ratio: float | None
    evidence_ids: tuple[str, ...]

    @property
    def score(self) -> float:
        # A censored trip outweighs the combined contribution of occupancy and headway.
        return 4 * self.censored_trips + min(1, self.max_load_ratio or 0) + min(2, self.headway_ratio or 0)

    @property
    def sustained(self) -> bool:
        return bool(self.evidence_ids)

    @property
    def needs_vehicle(self) -> bool:
        return self.sustained or (self.headway_ratio is not None and self.headway_ratio > 1)


def score(
    now: datetime, capacity: int, measurements: list[StopMeasurement], terminal: str,
    vehicles: list[VehicleState], measured_headway: int | None, target_headway: float | None,
) -> Priority:
    by_stop: dict[str, dict[str, StopMeasurement]] = defaultdict(dict)
    for row in measurements:
        if now - HISTORY < row.arrival_at <= now and row.stop_id != terminal:
            trips = by_stop[row.stop_id]
            trips.pop(row.trip_id, None)
            trips[row.trip_id] = row
    censored_trips = 0
    evidence: dict[str, None] = {}
    for stop in sorted(by_stop):
        rows = list(by_stop[stop].values())
        if rows[-1].arrival_at <= now - FRESH:
            continue
        streak = 0
        high: list[str] = []
        for row in reversed(rows):
            if row.observation and row.observation.agreement == "conflict":
                break
            if row.boardings.censored and len(high) == streak:
                streak += 1
            if row.load_after.value is None or row.load_after.value / capacity < HIGH_LOAD:
                break
            high.append(row.trip_id)
        censored_trips = max(censored_trips, streak)
        if len(high) >= 2:
            evidence.update(dict.fromkeys(high))
    load = max((v.load.value / v.capacity for v in vehicles if v.trip_id and v.load.value is not None), default=None)
    ratio = measured_headway / target_headway if measured_headway is not None and target_headway else None
    return Priority(censored_trips, load, ratio, tuple(evidence))
