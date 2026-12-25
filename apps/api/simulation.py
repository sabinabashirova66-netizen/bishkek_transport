"""Private event calendar and passenger state for the one-direction simulation."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from heapq import heappop, heappush
from itertools import count
from math import ceil
from statistics import mean, pstdev
import json
from random import Random

from apps.api.estimator import GpsReading, StopReading, timestamp
from apps.api.fares import FareTapEvent, FareTrip, tap
from apps.api.observations import Observations
from apps.api.recommender import HOLD_LIMIT_SECONDS, Command
from apps.api.route_geometry import RouteGeometry
from apps.api.scenario_config import ScenarioConfig, TransferConfig
from apps.api.schemas import Observation, RoadDelay, RunMetrics
from apps.api.transfer_rules import donor_block, has_donor_overload, has_smart_transfer_rules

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
    traffic_window: int = TRAFFIC_WINDOW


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
    # External disruption on alternating nominal dispatch slots at the first leg.
    # Its clock is shared by all policies, independently of their actual departures.
    nominal_seconds = config.cycle_minutes * 60 / config.active_vehicles
    traffic_window = 60 if config.alternating_delay_seconds else TRAFFIC_WINDOW
    traffic = tuple(
        tuple(
            traffic_rng.randrange(config.traffic_jitter_seconds + 1)
            + (config.alternating_delay_seconds if leg == 0 and int(bucket * traffic_window / nominal_seconds) % 2 else 0)
            for leg in range(legs)
        )
        for bucket in range(ceil(DURATION / traffic_window))
    )
    encoded = json.dumps([
        config.manifest_parameters(), stop_ids, seed, DURATION, traffic_window,
        [(p.second, p.origin, p.destination) for p in demand], traffic,
    ], sort_keys=True, separators=(",", ":"))
    return _Manifest(tuple(demand), traffic, sha256(encoded.encode()).hexdigest(), traffic_window)


@dataclass
class _Bus:
    fares: FareTrip | None = field(default=None, init=False)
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
    hold_active: bool = False
    holding_until_departure: Callable[[int, bool], None] | None = None
    transfer: tuple[Simulation, Callable[[int, bool], None] | None, bool] | None = None
    removed: bool = False
    origin_route: str | None = None
    normal_trips_after_transfer: int = 0
    trip_had_overload: bool = False
    origin_simulation: Simulation | None = None
    return_config: TransferConfig | None = None


class Simulation:
    def __init__(
        self, config: ScenarioConfig, stops: tuple[tuple[str, float, float], ...],
        seed: int, observations: Observations, geometry: RouteGeometry | None = None,
        *, vehicle_prefix: str = "bus",
    ) -> None:
        self.second = 0
        self._stops = stops
        self._geometry = geometry
        self._config = config
        self._seed = seed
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
        self._fleet_changed_at = 0
        self._departures: list[list[int]] = [[] for _ in stops[:-1]]
        self._denials: set[tuple[str, str]] = set()
        self._full_segments: set[tuple[str, str]] = set()
        self._served_bus_seconds = 0
        self._cycle = config.cycle_minutes * 60
        self._leg_seconds = max(1, self._cycle // (2 * (len(stops) - 1)))
        self._buses = [
            _Bus(f"{vehicle_prefix}-{i + 1:02}", i >= config.active_vehicles)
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

    @property
    def config(self) -> ScenarioConfig:
        return self._config

    @property
    def observations(self) -> Observations:
        return self._observations

    @property
    def stop_ids(self) -> tuple[str, ...]:
        return tuple(stop[0] for stop in self._stops)

    @property
    def route_id(self) -> str:
        return self._config.route_id

    @property
    def cycle_seconds(self) -> int:
        return self._cycle

    @property
    def leg_seconds(self) -> int:
        return self._leg_seconds

    def current_traffic(self) -> tuple[int, ...]:
        return self._current_traffic()

    def _current_traffic(self) -> tuple[int, ...]:
        bucket = min(self.second // self._manifest.traffic_window, len(self._manifest.traffic) - 1)
        return self._manifest.traffic[bucket]

    def bus(self, vehicle_id: str) -> _Bus | None:
        return next((item for item in self._buses if item.id == vehicle_id and not item.removed), None)

    def pending_transfers(self) -> int:
        return sum(not item.removed and item.transfer is not None for item in self._buses)

    def road_delays(self) -> list[RoadDelay]:
        return [
            RoadDelay(
                from_stop_id=self._stops[leg][0], to_stop_id=self._stops[leg + 1][0],
                base_seconds=self._leg_seconds, extra_seconds=delay,
            )
            for leg, delay in enumerate(self._current_traffic()) if delay > 0
        ]

    def hold_departure_times(self) -> dict[str, int]:
        return {
            bus.id: bus.departure - self.second
            for bus in self._buses if bus.hold_active and not bus.removed and bus.departure > self.second
        }

    def arrival_estimates(self) -> tuple[tuple[str, datetime], ...]:
        return tuple((bus.id, timestamp(bus.arrival)) for bus in self._buses
                     if bus.hold is None and bus.short_turn is None and bus.next_stop is not None
                     and bus.departure <= self.second < bus.arrival)

    def ready_reserves(self) -> tuple[str, ...]:
        return tuple(bus.id for bus in self._buses if bus.reserve and self.reserve_block(bus.id) is None)

    def reserve_block(self, vehicle_id: str) -> str | None:
        rules = self._config.reserve_constraints
        if rules is None:
            return None
        vehicle = rules.vehicles.get(vehicle_id)
        if vehicle is None:
            return "Нет параметров резервной машины"
        if rules.max_vehicle_length_m is not None and (
            vehicle.length_m is None or vehicle.length_m > rules.max_vehicle_length_m
        ):
            return "Длина машины неизвестна или превышает предел маршрута"
        if rules.require_route_passable and vehicle.route_passable is not True:
            return "Проходимость маршрута для машины не подтверждена"
        cycle = self._config.cycle_minutes * 60
        assignment = max(cycle, DURATION - self.second - 1)
        if rules.energy_per_cycle_percent is not None:
            required = ceil(assignment / cycle) * rules.energy_per_cycle_percent + rules.minimum_remaining_charge_percent
            if vehicle.charge_percent is None or vehicle.charge_percent < required:
                return "Заряд неизвестен или недостаточен для работы на линии"
        if rules.require_driver and (
            vehicle.driver_available is not True or vehicle.driver_shift_end_second is None
            or vehicle.driver_shift_end_second < self.second + 1 + assignment
        ):
            return "Нет доступного водителя с достаточным временем до конца смены"
        return None

    def reserve_unavailable_reason(self) -> str | None:
        reasons = dict.fromkeys(self.reserve_block(bus.id) for bus in self._buses if bus.reserve)
        return ". ".join(reason for reason in reasons if reason) or None

    def active_count(self) -> int:
        return sum(not bus.reserve and not bus.removed for bus in self._buses)

    def deployed_count(self) -> int:
        return sum(not bus.reserve and not bus.removed and bus.short_turn is None for bus in self._buses)

    @property
    def next_event(self) -> int:
        return self._calendar[0][0] if self._calendar else DURATION

    def measured_headway(self) -> int | None:
        if len(self._origin_arrivals) < 2 or self._origin_arrivals[-2] < self._fleet_changed_at:
            return None
        return self._origin_arrivals[-1] - self._origin_arrivals[-2]

    def hold_block(self, vehicle_id: str, trip_id: str | None, stop_id: str | None) -> str | None:
        bus = next((item for item in self._buses if item.id == vehicle_id and not item.removed), None)
        if (bus is None or not bus.trip or bus.trip != trip_id or bus.next_stop is None
                or self._stops[bus.next_stop][0] != stop_id or bus.next_stop == len(self._stops) - 1):
            return "Нет подходящего рейса до указанной остановки."
        if bus.hold or bus.holding_until_departure or bus.transfer or bus.short_turn:
            return "У автобуса уже есть незавершённое действие."
        return None

    def base_transfer_block(self, vehicle_id: str, trip_id: str | None, minimum: int) -> str | None:
        bus = self.bus(vehicle_id)
        if bus is None or bus.reserve or not bus.trip or bus.trip != trip_id:
            return "Нет подходящего автобуса на рейсе исходной линии."
        if bus.hold or bus.holding_until_departure or bus.transfer or bus.short_turn:
            return "У автобуса уже есть незавершённое действие."
        if self.deployed_count() - self.pending_transfers() <= minimum:
            return f"На исходной линии должно остаться не менее {minimum} автобусов."
        return None

    def transfer_block(self, vehicle_id: str, trip_id: str | None, minimum: int) -> str | None:
        if has_smart_transfer_rules(self._config) and self._config.transfer is not None:
            effective = self._config.transfer.model_copy(update={"minimum_source_vehicles": minimum})
            return donor_block(self, vehicle_id, trip_id, effective)
        return self.base_transfer_block(vehicle_id, trip_id, minimum)

    def schedule_transfer(self, command: Command, result: Callable[[int, bool], None],
                          *, destination: Simulation, minimum: int) -> bool:
        if self.transfer_block(command.vehicle_id, command.trip_id, minimum):
            return False
        bus = self.bus(command.vehicle_id)
        if bus is None:
            return False
        bus.transfer = (destination, result, False)
        return True

    def return_transfer_block(self, bus: _Bus | str | None, origin: Simulation | None) -> str | None:
        resolved = self.bus(bus) if isinstance(bus, str) else bus
        if resolved is None or resolved.removed or resolved.reserve or not resolved.trip:
            return "Нет подходящего автобуса на рейсе принимающей линии."
        if origin is None or resolved.origin_route is None or resolved.origin_route != origin.route_id:
            return "Автобус должен находиться на принимающей линии после перевода."
        if resolved.hold or resolved.holding_until_departure or resolved.transfer or resolved.short_turn:
            return "У автобуса уже есть незавершённое действие."
        return None

    def schedule_return_transfer(
        self, bus: _Bus | str | None, origin: Simulation, result: Callable[[int, bool], None] | None,
    ) -> bool:
        if self.second + 1 > DURATION or self.return_transfer_block(bus, origin) is not None:
            return False
        resolved = self.bus(bus) if isinstance(bus, str) else bus
        if resolved is None:
            return False
        resolved.transfer = (origin, result, True)
        return True

    def dispatch_reserve(self) -> bool:
        ready = self.ready_reserves()
        return bool(ready and self.schedule_command(Command("DISPATCH_RESERVE", ready[0]), lambda *_: None))

    def schedule_command(self, command: Command, result: Callable[[int, bool], None],
                         *, complete_hold: bool = False) -> bool:
        if self.second + 1 > DURATION:
            return False
        for index, bus in enumerate(self._buses):
            if bus.id != command.vehicle_id or bus.removed:
                continue
            if command.kind == "HOLD":
                if (not 0 < command.seconds <= HOLD_LIMIT_SECONDS or bus.hold is not None or bus.short_turn is not None
                        or bus.transfer or bus.holding_until_departure or bus.trip != command.trip_id
                        or bus.next_stop is None or self._stops[bus.next_stop][0] != command.stop_id):
                    return False
                if complete_hold:
                    def begin(at: int, applied: bool) -> None:
                        if applied:
                            bus.holding_until_departure = result
                        else:
                            result(at, False)
                    bus.hold = (bus.next_stop, command.seconds, begin)
                else:
                    bus.hold = (bus.next_stop, command.seconds, result)
                return True
            if command.kind == "TRANSFER" or not bus.reserve or self.reserve_block(bus.id) is not None:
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
            if bus.holding_until_departure is not None:
                bus.holding_until_departure(self.second, False)
                bus.holding_until_departure = None
            if bus.transfer is not None:
                if bus.transfer[1] is not None:
                    bus.transfer[1](self.second, False)
                bus.transfer = None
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
        if bus.removed:
            return
        if start:
            bus.trip_count += 1
            bus.trip = f"{bus.id}-trip-{bus.trip_count}"
            bus.trip_start = self.second
            bus.stop = 0
            bus.trip_had_overload = False
        else:
            assert bus.next_stop is not None
            bus.stop = bus.next_stop
        assert bus.trip is not None
        before = len(bus.onboard)
        leaving = [p.index for p in bus.onboard if p.destination == bus.stop]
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
                    self._denials.add((self._stops[bus.stop][0], bus.trip))
                    self._missed_first += int(first_attempt)
            self._queues[bus.stop] = waiting
        dwell = 5 + 2 * boarded + alighted
        if bus.hold is not None and bus.hold[0] == bus.stop:
            _, delay, result = bus.hold
            result(self.second, not terminal)
            if not terminal:
                dwell += delay
                bus.hold_active = True
            bus.hold = None
        if start and bus.release is not None:
            bus.release(self.second, True)
            bus.release = None
        bus.next_stop = None if terminal else bus.stop + 1
        bus.departure = bus.arrival = self.second + dwell
        _, longitude, latitude = self._stops[bus.stop]
        next_id = None if terminal else self._stops[bus.stop + 1][0]
        self._observations.gps_event(self.second, GpsReading(bus.id, bus.trip, longitude, latitude, next_id, self.second))
        stop_id = self._stops[bus.stop][0]
        mode = self._config.observation_mode
        doors = None if self._config.door_counter_failure or mode == "sensor_failure" else (boarded, alighted)
        observation = (Observation(primary_source="none", coverage="unavailable",
                                   reason="Оба источника недоступны") if mode == "sensor_failure" else None)
        if mode in ("fare_complete", "fare_partial"):
            if start:
                bus.fares = FareTrip(bus.trip, bus.id, tuple(s[0] for s in self._stops[:end + 1]),
                                     self._config.capacity, mode == "fare_partial")
            assert bus.fares is not None
            taps: list[FareTapEvent] = []
            for passenger_id in leaving:
                event = tap(self._seed, passenger_id, "EXIT", self._config.fare_miss_rate,
                            bus.trip, bus.id, stop_id, self.second)
                if event:
                    taps.append(event)
            for rider in bus.onboard[len(bus.onboard) - boarded:]:
                event = tap(self._seed, rider.index, "ENTRY", self._config.fare_miss_rate,
                            bus.trip, bus.id, stop_id, self.second)
                if event:
                    taps.append(event)
            observation = bus.fares.collect(stop_id, self.second, taps, doors)
            if terminal:
                bus.fares = None
        entries, exits = doors if doors is not None else (None, None)
        if observation and observation.primary_source != "door_counters":
            entries = observation.fare_entries if observation.coverage == "complete" else None
            exits = observation.fare_exits if observation.coverage == "complete" else None
        self._observations.stop(StopReading(
            self.second, bus.id, bus.trip, stop_id, exits, entries,
            self._config.capacity, terminal, starts_empty=start,
            full_route=bus.short_turn is None,
        ), observation)
        if bus.origin_route is not None and self._observations.measurements:
            latest = self._observations.measurements[-1]
            if latest.trip_id == bus.trip and (
                latest.boardings.censored
                or (latest.load_after.value is not None and latest.load_after.value + 1e-9 >= 0.90 * self._config.capacity)
            ):
                bus.trip_had_overload = True
        if terminal:
            self._schedule(self.second + dwell, "return", index)
        else:
            self._schedule(bus.departure, "depart", index)

    def _depart(self, index: int) -> None:
        bus = self._buses[index]
        bus.hold_active = False
        assert bus.trip is not None
        if bus.holding_until_departure is not None:
            bus.holding_until_departure(self.second, True)
            bus.holding_until_departure = None
        if bus.short_turn is None:
            self._departures[bus.stop].append(self.second)
        if len(bus.onboard) == self._config.capacity:
            self._full_segments.add((self._stops[bus.stop][0], bus.trip))
        bus.arrival = self.second + self._leg_seconds + self._current_traffic()[bus.stop]
        self._schedule(bus.arrival, "arrive", index)

    def _return(self, index: int) -> None:
        bus = self._buses[index]
        if bus.removed:
            return
        self._served_bus_seconds += self.second - bus.trip_start
        bus.trip = None
        if bus.origin_route is not None:
            if bus.trip_had_overload:
                bus.normal_trips_after_transfer = 0
            else:
                bus.normal_trips_after_transfer += 1
            bus.trip_had_overload = False
        if bus.transfer is not None:
            destination, result, returning = bus.transfer
            bus.transfer = None
            self._execute_transfer(bus, destination, result, returning)
            return
        if self._should_auto_return(bus):
            assert bus.origin_simulation is not None
            self._execute_transfer(bus, bus.origin_simulation, None, True)
            return
        if bus.short_turn is not None:
            self._schedule(self.second + bus.short_turn[1], "reserve_ready", index)
        else:
            self._schedule(max(self.second + self._cycle // 4, bus.trip_start + self._cycle), "start", index)

    def _execute_transfer(
        self, bus: _Bus, destination: Simulation, result: Callable[[int, bool], None] | None, returning: bool,
    ) -> None:
        bus.removed = True
        self._fleet_changed_at = self.second
        destination._fleet_changed_at = self.second
        incoming = _Bus(
            bus.id, False, trip_count=bus.trip_count, release=result,
            origin_route=None if returning else self.route_id,
            origin_simulation=None if returning else self,
            return_config=None if returning else self._config.transfer,
        )
        destination._buses.append(incoming)
        destination._schedule(self.second, "start", len(destination._buses) - 1)

    def _should_auto_return(self, bus: _Bus) -> bool:
        if bus.origin_route is None or bus.origin_simulation is None or bus.return_config is None:
            return False
        target_trips = bus.return_config.return_after_normal_trips
        if target_trips is not None and bus.normal_trips_after_transfer >= target_trips:
            return True
        return bool(bus.return_config.return_on_donor_overload) and has_donor_overload(bus.origin_simulation)

    def departure_times(self) -> dict[str, int]:
        return {
            bus.id: bus.departure - self.second
            for bus in self._buses
            if bus.trip is not None and bus.next_stop is not None and self.second < bus.departure
        }

    def stopped_vehicles(self) -> dict[str, str]:
        return {
            bus.id: self._stops[bus.stop][0] for bus in self._buses
            if bus.trip is not None and self.second < bus.departure
        }

    def gps(self) -> tuple[GpsReading, ...]:
        readings = []
        for bus in self._buses:
            if bus.removed:
                continue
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


    def research_metrics(
        self, estimates: list[tuple[str, int, int, float | None]],
        alerts: set[tuple[str, str]],
    ) -> dict[str, object]:
        if self.second != DURATION:
            raise ValueError("Research metrics require a completed run")
        errors = []
        for stop_id, start, end, rate in estimates:
            if rate is None or end <= start:
                continue
            actual = sum(
                start <= passenger.second < end and self._stops[passenger.origin][0] == stop_id
                for passenger in self._manifest.demand
            ) * 3600 / (end - start)
            errors.append(abs(rate - actual))
        deviations = {}
        for stop, departures in zip(self._stops, self._departures):
            gaps = [b - a for a, b in zip(departures, departures[1:])]
            deviations[stop[0]] = {
                "intervals": len(gaps),
                "sd_minutes": pstdev(gaps) / 60 if len(gaps) > 1 else None,
            }
        origin_gaps = [b - a for a, b in zip(self._origin_arrivals, self._origin_arrivals[1:])]
        return {
            "origin_arrival_sd_minutes": pstdev(origin_gaps) / 60 if len(origin_gaps) > 1 else None,
            "departure_headways": deviations,
            "full_trip_segments": len(self._full_segments),
            "passengers_arrived": self._generated,
            "waiting_at_horizon": sum(map(len, self._queues)),
            "demand_samples": len(estimates),
            "demand_available": len(errors),
            "demand_mae_passengers_per_hour": mean(errors) if errors else None,
            "capacity_alerts": len(alerts),
            "false_capacity_alerts": len(alerts - self._denials),
        }

    def metrics(self, run_id: str, completed_at: datetime, rejections: int, *other_lines: "Simulation") -> RunMetrics:
        lines = (self, *other_lines)
        if any(line.second != DURATION for line in lines):
            raise ValueError("Метрики доступны после завершения прогона")
        waits = sorted(
            [wait for line in lines for wait in line._boarded_waits]
            + [DURATION - p.second for line in lines for queue in line._queues for p in queue]
        )
        headways = sorted(b - a for line in lines for a, b in zip(line._origin_arrivals, line._origin_arrivals[1:]))
        bus_seconds = sum(line._served_bus_seconds for line in lines) + sum(
            DURATION - bus.trip_start for line in lines for bus in line._buses if bus.trip is not None
        )
        attempts = sum(len(line._first_attempted) for line in lines)
        return RunMetrics(
            run_id=run_id, completed_at=completed_at,
            mean_wait_minutes=mean(waits) / 60 if waits else 0,
            p90_wait_minutes=waits[ceil(0.9 * len(waits)) - 1] / 60 if waits else 0,
            missed_first_boarding_ratio=sum(line._missed_first for line in lines) / attempts if attempts else 0,
            passenger_wait_minutes=sum(waits) / 60,
            overloaded_trip_count=sum(len(line._overloaded_trips) for line in lines),
            mean_headway_minutes=mean(headways) / 60 if headways else 0,
            p95_headway_minutes=headways[ceil(0.95 * len(headways)) - 1] / 60 if headways else 0,
            bus_hours=bus_seconds / 3600,
            decision_rejection_count=rejections,
        )
