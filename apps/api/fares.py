"""Trip-local synthetic registrations. Only aggregate counts leave this module."""

from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from apps.api.schemas import Observation


@dataclass(frozen=True)
class FareTapEvent:
    event_id: str
    session: str
    trip_id: str
    vehicle_id: str
    stop_id: str
    second: int
    kind: Literal["ENTRY", "EXIT"]


def tap(seed: int, passenger: int, kind: Literal["ENTRY", "EXIT"], miss_rate: float,
        trip: str, vehicle: str, stop: str, second: int) -> FareTapEvent | None:
    # Separate deterministic draws for each physical journey, independent of policy.
    key = f"fare:{seed}:{passenger}"
    draw = int.from_bytes(sha256(f"{key}:{kind}".encode()).digest()[:8], "big")
    if draw < miss_rate * 2**64:
        return None
    session = sha256(f"{key}:{trip}".encode()).hexdigest()
    return FareTapEvent(f"{session}:{kind}", session, trip, vehicle, stop, second, kind)


class FareTrip:
    def __init__(self, trip: str, vehicle: str, stops: tuple[str, ...], capacity: int, partial: bool):
        self.trip, self.vehicle, self.stops = trip, vehicle, stops
        self.capacity, self.partial = capacity, partial
        self.seen: set[str] = set()
        self.active: set[str] = set()
        self.index = 0
        self.last = -1
        self.invalid = False

    def collect(self, stop: str, second: int, events: Iterable[FareTapEvent],
                doors: tuple[int, int] | None) -> Observation:
        if (self.index >= len(self.stops) or self.stops[self.index] != stop
                or second < 0 or second < self.last):
            raise ValueError("Нарушены порядок остановок или время рейса")
        batch = list(events)
        for event in batch:
            if event.event_id not in self.seen and (
                (event.trip_id, event.vehicle_id, event.stop_id, event.second) != (self.trip, self.vehicle, stop, second)
                or event.kind not in ("ENTRY", "EXIT") or not event.session or not event.event_id
            ):
                raise ValueError("Регистрация вне текущего рейса или остановки")
        self.index += 1
        self.last = second
        entries = exits = 0
        unmatched = False
        for event in batch:
            if event.event_id in self.seen:
                continue
            self.seen.add(event.event_id)
            if event.kind == "ENTRY":
                if event.session in self.active:
                    self.invalid = True
                    continue
                self.active.add(event.session)
                entries += 1
                if not self.partial and len(self.active) > self.capacity:
                    self.invalid = True
            else:
                if event.session not in self.active:
                    unmatched = True
                self.active.discard(event.session)
                exits += 1
        terminal = self.index == len(self.stops)
        if not self.partial and (unmatched or len(self.active) > self.capacity or (terminal and self.active)):
            self.invalid = True
        if terminal:
            self.active.clear()
            self.seen.clear()
        if doors is not None and self.partial:
            consistent = entries <= doors[0] and exits <= doors[1] and not self.invalid
            return Observation(primary_source="door_counters", coverage="complete",
                               agreement="consistent" if consistent else "conflict",
                               fare_entries=entries, fare_exits=exits,
                               reason=None if consistent else "Регистрации расходятся со счётчиками")
        if self.invalid:
            return Observation(primary_source="none", coverage="unavailable",
                               agreement="conflict", reason="Нарушен баланс регистраций")
        return Observation(primary_source="fare", coverage="partial" if self.partial else "complete",
                           fare_entries=entries, fare_exits=exits,
                           reason="Неполные регистрации без счётчиков" if self.partial else None)
