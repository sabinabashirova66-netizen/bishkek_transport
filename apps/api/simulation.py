"""Private event calendar and passenger state for the one-direction simulation."""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from heapq import heappop, heappush
from itertools import count
from math import ceil
from statistics import mean
import json
from random import Random

from apps.api.estimator import GpsReading, StopReading, timestamp
from apps.api.observations import Observations
from apps.api.recommender import HOLD_LIMIT_SECONDS, Command
from apps.api.route_geometry import RouteGeometry
from apps.api.scenario_config import ScenarioConfig
from apps.api.schemas import RunMetrics

DURATION = 7200
TRAFFIC_WINDOW = 300


@dataclass(frozen=True)
class _SimPassenger:
    second: int
    origin: int
    destination: int
    index: int


@dataclass(frozen=True)
class _Manifest:
    demand: tuple[_SimPassenger, ...]
    traffic: tuple[tuple[int, ...], ...]
    digest: str


def _manifest(config: ScenarioConfig, stop_ids: tuple[str, ...], seed: int) -> _Manifest:
    demand_rng = Random(f"demand:{seed}")
    traffic_rng = Random(f"traffic:{seed}")
    legs = len(stop_ids) - 1
    demand: list[_SimPassenger] = []
    second = 0.0
    while True:
        second += demand_rng.expovariate(config.demand_passengers_per_hour / 3600)
        if second >= DURATION:
            break
        origin = demand_rng.choices(range(legs), weights=range(legs, 0, -1))[0]
        demand.append(_SimPassenger(int(second), origin, demand_rng.randrange(origin + 1, legs + 1), len(demand)))
    traffic = tuple(
        tuple(traffic_rng.randrange(0, 91) for _ in range(legs))
        for _ in range(DURATION // TRAFFIC_WINDOW)
    )
    encoded = json.dumps([
        config.model_dump(), stop_ids, seed, DURATION, TRAFFIC_WINDOW,
        [(p.second, p.origin, p.destination) for p in demand], traffic,
    ], sort_keys=True, separators=(",", ":"))
    return _Manifest(tuple(demand), traffic, sha256(encoded.encode()).hexdigest())


@dataclass
class _Bus:
    id: str
    reserve: bool
    trip: str | None = None
    trip_count: int = 0
    onboard: list[_SimPassenger] = field(default_factory=list)
    stop: int = 0
    next_stop: int | None = None
    trip_start: int = 0
    departure: int = 0
    arrival: int = 0
    short_turn: tuple[int, int] | None = None
    hold: tuple[int, int, Callable[[int, bool], None]] | None = None
    release: Callable[[int, bool], None] | None = None


class Simulation:
    def __init__(
        self, config: ScenarioConfig, stops: tuple[tuple[str, float, float], ...],
        seed: int, observations: Observations, geometry: RouteGeometry | None = None,
    ) -> None:
        self.second = 0
        self._stops = stops
        self._geometry = geometry
        self._config = config
        self._observations = observations
        self._manifest = _manifest(config, tuple(stop[0] for stop in stops), seed)
        self._queues: list[deque[_SimPassenger]] = [deque() for _ in stops]
        self._alighted = 0
        self._generated = 0
        self._first_attempted: set[int] = set()
        self._missed_first = 0
        self._boarded_waits: list[int] = []
        self._overloaded_trips: set[str] = set()
        self._origin_arrivals: list[int] = []
        self._served_bus_seconds = 0
        self._cycle = config.cycle_minutes * 60
        self._leg_seconds = max(1, self._cycle // (2 * (len(stops) - 1)))
        self._buses = [
            _Bus(f"bus-{i + 1:02}", i >= config.active_vehicles)
            for i in range(config.active_vehicles + config.reserve_vehicles)
        ]
        self._order = count()
        self._calendar: list[tuple[int, int, int, str, int]] = []
        for index, passenger in enumerate(self._manifest.demand):
            self._schedule(passenger.second, "demand", index)
        for index in range(config.active_vehicles):
            self._schedule(index * self._cycle // config.active_vehicles, "start", index)

    @property
    def manifest_hash(self) -> str:
        return self._manifest.digest

    def arrival_estimates(self) -> tuple[tuple[str, datetime], ...]:
        return tuple((bus.id, timestamp(bus.arrival)) for bus in self._buses
                     if bus.hold is None and bus.short_turn is None and bus.next_stop is not None
                     and bus.departure <= self.second < bus.arrival)

    def ready_reserves(self) -> tuple[str, ...]:
        return tuple(bus.id for bus in self._buses if bus.reserve)

    def deployed_count(self) -> int:
        return sum(not bus.reserve and bus.short_turn is None for bus in self._buses)

    def dispatch_reserve(self) -> bool:
        ready = self.ready_reserves()
        return bool(ready and self.schedule_command(Command("DISPATCH_RESERVE", ready[0]), lambda *_: None))

    def schedule_command(self, command: Command, result: Callable[[int, bool], None]) -> bool:
        if self.second + 1 > DURATION:
            return False
        for index, bus in enumerate(self._buses):
            if bus.id != command.vehicle_id:
                continue
            if command.kind == "HOLD":
                if (not 0 < command.seconds <= HOLD_LIMIT_SECONDS or bus.hold is not None or bus.short_turn is not None or bus.trip != command.trip_id
                        or bus.next_stop is None or self._stops[bus.next_stop][0] != command.stop_id):
                    return False
                bus.hold = (bus.next_stop, command.seconds, result)
                return True
            if not bus.reserve:
                return False
            if command.kind == "SHORT_TURN":
                turn = next((i for i, stop in enumerate(self._stops) if stop[0] == command.stop_id), None)
                if turn is None or not 0 < turn < len(self._stops) - 1:
                    return False
                bus.short_turn = (turn, command.seconds)
            bus.reserve = False
            bus.release = result
            self._schedule(self.second + 1, "start", index)
            return True
        return False

    def finish_commands(self) -> None:
        for bus in self._buses:
            if bus.hold is not None:
                bus.hold[2](self.second, False)
                bus.hold = None
            if bus.release is not None:
                bus.release(self.second, False)
                bus.release = None

    def _schedule(self, second: int, kind: str, index: int) -> None:
        # Demand joins the queue before buses service the same timestamp.
        heappush(self._calendar, (second, int(kind != "demand"), next(self._order), kind, index))

    def advance(self, seconds: int) -> None:
        target = min(DURATION, self.second + seconds)
        while self._calendar and self._calendar[0][0] <= target:
            self.second, _, _, kind, index = heappop(self._calendar)
            if kind == "demand":
                passenger = self._manifest.demand[index]
                self._queues[passenger.origin].append(passenger)
                self._generated += 1
            elif kind == "depart":
                self._depart(index)
            elif kind == "return":
                self._return(index)
            elif kind == "reserve_ready":
                self._buses[index].reserve = True
                self._buses[index].short_turn = None
            else:
                self._arrive(index, start=kind == "start")
        self.second = target

    def _arrive(self, index: int, *, start: bool) -> None:
        bus = self._buses[index]
        if start:
            bus.trip_count += 1
            bus.trip = f"{bus.id}-trip-{bus.trip_count}"
            bus.trip_start = self.second
            bus.stop = 0
        else:
            assert bus.next_stop is not None
            bus.stop = bus.next_stop
        assert bus.trip is not None
        before = len(bus.onboard)
        bus.onboard = [p for p in bus.onboard if p.destination != bus.stop]
        alighted = before - len(bus.onboard)
        self._alighted += alighted
        queue = self._queues[bus.stop]
        end = bus.short_turn[0] if bus.short_turn else len(self._stops) - 1
        terminal = bus.stop == end
        free = self._config.capacity - len(bus.onboard)
        boarded = 0
        if start and bus.short_turn is None:
            self._origin_arrivals.append(self.second)
        if not terminal:
            waiting: deque[_SimPassenger] = deque()
            for passenger in queue:
                if passenger.destination > end:
                    waiting.append(passenger)
                    continue
                first_attempt = passenger.index not in self._first_attempted
                self._first_attempted.add(passenger.index)
                if boarded < free:
                    bus.onboard.append(passenger)
                    self._boarded_waits.append(self.second - passenger.second)
                    boarded += 1
                else:
                    waiting.append(passenger)
                    self._overloaded_trips.add(bus.trip)
                    self._missed_first += int(first_attempt)
            self._queues[bus.stop] = waiting
        dwell = 5 + 2 * boarded + alighted
        if bus.hold is not None and bus.hold[0] == bus.stop:
            _, delay, result = bus.hold
            result(self.second, not terminal)
            if not terminal:
                dwell += delay
            bus.hold = None
        if start and bus.release is not None:
            bus.release(self.second, True)
            bus.release = None
        bus.next_stop = None if terminal else bus.stop + 1
        bus.departure = bus.arrival = self.second + dwell
        _, longitude, latitude = self._stops[bus.stop]
        next_id = None if terminal else self._stops[bus.stop + 1][0]
        self._observations.gps_event(self.second, GpsReading(bus.id, bus.trip, longitude, latitude, next_id, self.second))
        self._observations.stop(StopReading(
            self.second, bus.id, bus.trip, self._stops[bus.stop][0],
            alighted, boarded, self._config.capacity, terminal, starts_empty=start,
            full_route=bus.short_turn is None,
        ))
        if terminal:
            self._schedule(self.second + dwell, "return", index)
        else:
            self._schedule(bus.departure, "depart", index)

    def _depart(self, index: int) -> None:
        bus = self._buses[index]
        bucket = min(self.second // TRAFFIC_WINDOW, len(self._manifest.traffic) - 1)
        bus.arrival = self.second + self._leg_seconds + self._manifest.traffic[bucket][bus.stop]
        self._schedule(bus.arrival, "arrive", index)

    def _return(self, index: int) -> None:
        bus = self._buses[index]
        self._served_bus_seconds += self.second - bus.trip_start
        bus.trip = None
        if bus.short_turn is not None:
            self._schedule(self.second + bus.short_turn[1], "reserve_ready", index)
        else:
            self._schedule(max(self.second + self._cycle // 4, bus.trip_start + self._cycle), "start", index)

    def gps(self) -> tuple[GpsReading, ...]:
        readings = []
        for bus in self._buses:
            if bus.trip is None:
                readings.append(GpsReading(bus.id, None, None, None, None))
                continue
            _, longitude, latitude = self._stops[bus.stop]
            next_id = None
            if bus.next_stop is not None:
                next_id, end_longitude, end_latitude = self._stops[bus.next_stop]
                if self.second > bus.departure and bus.arrival > bus.departure:
                    fraction = (self.second - bus.departure) / (bus.arrival - bus.departure)
                    if self._geometry is None:
                        longitude += (end_longitude - longitude) * fraction
                        latitude += (end_latitude - latitude) * fraction
                    else:
                        longitude, latitude = self._geometry.position(bus.stop, bus.next_stop, fraction)
            readings.append(GpsReading(bus.id, bus.trip, longitude, latitude, next_id, self.second))
        return tuple(readings)


    def metrics(self, run_id: str, completed_at: datetime, rejections: int) -> RunMetrics:
        if self.second != DURATION:
            raise ValueError("Метрики доступны после завершения прогона")
        waits = sorted([
            *self._boarded_waits,
            *(DURATION - p.second for queue in self._queues for p in queue),
        ])
        headways = sorted(b - a for a, b in zip(self._origin_arrivals, self._origin_arrivals[1:]))
        bus_seconds = self._served_bus_seconds + sum(
            DURATION - bus.trip_start for bus in self._buses if bus.trip is not None
        )
        return RunMetrics(
            run_id=run_id, completed_at=completed_at,
            mean_wait_minutes=mean(waits) / 60 if waits else 0,
            p90_wait_minutes=waits[ceil(0.9 * len(waits)) - 1] / 60 if waits else 0,
            missed_first_boarding_ratio=self._missed_first / len(self._first_attempted)
            if self._first_attempted else 0,
            passenger_wait_minutes=sum(waits) / 60,
            overloaded_trip_count=len(self._overloaded_trips),
            mean_headway_minutes=mean(headways) / 60 if headways else 0,
            p95_headway_minutes=headways[ceil(0.95 * len(headways)) - 1] / 60 if headways else 0,
            bus_hours=bus_seconds / 3600,
            decision_rejection_count=rejections,
        )
