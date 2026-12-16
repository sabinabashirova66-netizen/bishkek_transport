"""A3 calculations from aggregate observations and route metadata."""

from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median

from apps.api.schemas import (
    Alert, Confidence, DataValue, DemandEstimate, Observation, Position, StopMeasurement, ValueStatus, VehicleState,
)

START = datetime(2026, 12, 5, 1, tzinfo=UTC)
WINDOW = timedelta(minutes=15)
BISHKEK_OFFSET = timedelta(hours=6)  # Fixed UTC+6 for the prototype's dates.
GPS_MAX_AGE_SECONDS = 30
MIN_SAMPLES = 3
RECENT_HEADWAYS = 5


def timestamp(second: int) -> datetime:
    return START + timedelta(seconds=second)


@dataclass(frozen=True)
class StopReading:
    second: int
    vehicle_id: str
    trip_id: str
    stop_id: str
    alighted: int | None
    boarded: int | None
    capacity: int
    terminal: bool
    starts_empty: bool = False
    full_route: bool = True


@dataclass(frozen=True)
class GpsReading:
    vehicle_id: str
    trip_id: str | None
    longitude: float | None
    latitude: float | None
    next_stop_id: str | None
    observed_second: int | None = None

    def position_at(self, second: int) -> Position | None:
        if self.observed_second is None or not 0 <= second - self.observed_second <= GPS_MAX_AGE_SECONDS:
            return None
        if self.longitude is None or self.latitude is None:
            return None
        if -180 <= self.longitude <= 180 and -90 <= self.latitude <= 90:
            return Position(longitude=self.longitude, latitude=self.latitude)
        return None


@dataclass(frozen=True)
class ServedInterval:
    """An aggregate from two consecutive uncensored stops with valid arrival times."""

    stop_id: str
    direction_id: str
    previous_at: datetime
    arrival_at: datetime
    boardings: int


@dataclass(frozen=True)
class SegmentLoad:
    from_stop_id: str
    to_stop_id: str
    vehicle_id: str
    trip_id: str
    load_ratio: DataValue
    observed_flow: DataValue


def measured(value: float, unit: str, source: str, at: datetime) -> DataValue:
    return DataValue(value=value, unit=unit, status=ValueStatus.measured,
                     confidence=Confidence.high, source=source, observed_at=at)


def unavailable(unit: str, source: str | None = None) -> DataValue:
    return DataValue(unit=unit, status=ValueStatus.unavailable,
                     confidence=Confidence.insufficient_data, source=source)


def robust_estimate(values: list[float], unit: str, source: str, at: datetime,
                    confidence: Confidence) -> DataValue:
    if len(values) < MIN_SAMPLES:
        return unavailable(unit, source)
    return DataValue(value=median(values), lower=min(values), upper=max(values), unit=unit,
                     status=ValueStatus.estimated, confidence=confidence, source=source, observed_at=at)


def window_start(at: datetime) -> datetime:
    local = at.astimezone(UTC) + BISHKEK_OFFSET
    return local.replace(minute=local.minute // 15 * 15, second=0, microsecond=0) - BISHKEK_OFFSET


def window_key(at: datetime) -> tuple[int, int, int]:
    local = window_start(at) + BISHKEK_OFFSET
    return local.weekday(), local.hour, local.minute


class Estimator:
    def __init__(self, direction_id: str = "", stop_ids: tuple[str, ...] = (),
                 history: Iterable[ServedInterval] = ()) -> None:
        self._direction_id = direction_id
        self._next_stop = dict(zip(stop_ids, stop_ids[1:]))
        self._origin = stop_ids[0] if stop_ids else None
        self._measurements: list[StopMeasurement] = []
        self._seen: set[tuple[str, str, str]] = set()
        self._latest_trip: dict[tuple[str, str], StopMeasurement] = {}
        self._latest_stop: dict[str, StopMeasurement] = {}
        self._full_route_measurements: list[StopMeasurement] = []
        self._history = set(history)
        self._headways: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=RECENT_HEADWAYS))
        self._profiles: list[SegmentLoad] = []
        self._full_streak: dict[str, deque[str]] = defaultdict(lambda: deque(maxlen=2))
        self._censored_at: dict[str, datetime] = {}

    @property
    def measurements(self) -> list[StopMeasurement]:
        return self._measurements.copy()

    @property
    def full_route_measurements(self) -> list[StopMeasurement]:
        return self._full_route_measurements.copy()

    @property
    def segment_profile(self) -> list[SegmentLoad]:
        return self._profiles.copy()

    def stop(self, reading: StopReading, gps: GpsReading | None = None) -> StopMeasurement | None:
        trip_key = reading.vehicle_id, reading.trip_id
        key = (*trip_key, reading.stop_id)
        if key in self._seen:
            return None
        self._seen.add(key)
        at = timestamp(reading.second)
        previous_trip = self._latest_trip.get(trip_key)
        before: float | None = None
        if previous_trip is None:
            if reading.starts_empty and (self._origin is None or reading.stop_id == self._origin):
                before = 0
        elif at >= previous_trip.arrival_at and (
            self._origin is None or self._next_stop.get(previous_trip.stop_id) == reading.stop_id
        ):
            before = previous_trip.load_after.value
        boarded = self._counter(reading.boarded, reading.capacity, at)
        alighted = self._counter(reading.alighted, reading.capacity, at)
        load = unavailable("passengers", "derived_from_counters")
        exits = alighted.value
        if before is not None and exits is not None and exits > before:
            alighted = unavailable("passengers", "door_counters")
            exits = None
        entries = boarded.value
        if before is not None and exits is not None and entries is not None:
            remaining = before - exits
            if entries > reading.capacity - remaining:
                boarded = unavailable("passengers", "door_counters")
            else:
                load = measured(remaining + entries, "passengers", "derived_from_counters", at)
                boarded.censored = not reading.terminal and load.value == reading.capacity

        previous_stop = self._latest_stop.get(reading.stop_id) if reading.full_route else None
        arrival_verified = (
            gps is not None and (gps.vehicle_id, gps.trip_id) == trip_key
            and gps.observed_second == reading.second and gps.position_at(reading.second) is not None
            and (previous_stop is None or at >= previous_stop.arrival_at)
        )
        headway = unavailable("minutes", "GPS")
        if arrival_verified and previous_stop is not None and previous_stop.headway_minutes.observed_at is not None:
            elapsed = (at - previous_stop.arrival_at).total_seconds() / 60
            if elapsed > 0:
                headway = measured(elapsed, "minutes", "GPS", at)
                self._headways[reading.stop_id].append(elapsed)
        if arrival_verified:
            # Retain a verified arrival even when the interval preceding it was unavailable.
            headway.observed_at = at

        observation = (Observation(primary_source="door_counters", coverage="complete")
                       if load.value is not None else
                       Observation(primary_source="none", coverage="unavailable",
                                   reason="Нет достоверного баланса дверных счётчиков"))
        measurement = StopMeasurement(
            observation=observation,
            vehicle_id=reading.vehicle_id, trip_id=reading.trip_id, stop_id=reading.stop_id,
            arrival_at=at, boardings=boarded, alightings=alighted, load_after=load, headway_minutes=headway,
        )
        self._measurements.append(measurement)
        if previous_trip is None or at >= previous_trip.arrival_at:
            self._latest_trip[trip_key] = measurement
        if reading.full_route:
            self._full_route_measurements.append(measurement)
        if reading.full_route and (previous_stop is None or at >= previous_stop.arrival_at):
            self._latest_stop[reading.stop_id] = measurement
            self._update_estimates(measurement, previous_stop, reading)
        return measurement

    @staticmethod
    def _counter(value: int | None, capacity: int, at: datetime) -> DataValue:
        if type(value) is int and 0 <= value <= capacity:
            return measured(value, "passengers", "door_counters", at)
        return unavailable("passengers", "door_counters")

    def _update_estimates(self, item: StopMeasurement, previous: StopMeasurement | None,
                          reading: StopReading) -> None:
        if reading.terminal:
            return
        streak = self._full_streak[item.stop_id]
        if item.boardings.censored:
            streak.append(item.trip_id)
            self._censored_at[item.stop_id] = item.arrival_at
        else:
            streak.clear()

        load = item.load_after.value
        headway = item.headway_minutes.value
        next_stop = self._next_stop.get(item.stop_id)
        if next_stop is not None:
            ratio = unavailable("ratio")
            flow = unavailable("passengers/hour")
            if load is not None:
                ratio = measured(load / reading.capacity, "ratio", "derived_from_counters", item.arrival_at)
                if headway is not None:
                    flow = DataValue(
                        value=60 * load / headway, unit="passengers/hour", status=ValueStatus.estimated,
                        confidence=Confidence.low, source="load_and_headway", observed_at=item.arrival_at,
                        censored=item.boardings.censored,
                    )
            self._profiles.append(SegmentLoad(item.stop_id, next_stop, item.vehicle_id, item.trip_id, ratio, flow))

        if (previous is not None and headway is not None and item.boardings.value is not None
                and load is not None and not item.boardings.censored
                and previous.load_after.value is not None and not previous.boardings.censored):
            self._history.add(ServedInterval(
                item.stop_id, self._direction_id, previous.arrival_at, item.arrival_at, int(item.boardings.value),
            ))

    def headway_forecast(self, stop_id: str, now: datetime) -> DataValue:
        latest = self._latest_stop.get(stop_id)
        if latest is None or latest.headway_minutes.value is None or now - latest.arrival_at >= WINDOW:
            return unavailable("minutes", "recent_headway_median")
        return robust_estimate(list(self._headways[stop_id]), "minutes", "recent_headway_median",
                               latest.arrival_at, Confidence.low)

    def demand(self, now: datetime) -> list[DemandEstimate]:
        start = window_start(now)
        samples: dict[str, list[ServedInterval]] = defaultdict(list)
        for sample in self._history:
            if (sample.direction_id == self._direction_id
                    and sample.previous_at < sample.arrival_at <= now and sample.boardings >= 0
                    and window_start(sample.previous_at) == window_start(sample.arrival_at)
                    and window_key(sample.arrival_at) == window_key(now)):
                samples[sample.stop_id].append(sample)
        estimates = []
        for stop_id in self._next_stop:
            intervals = samples[stop_id]
            days = {sample.arrival_at.date() for sample in intervals}
            rates = [3600 * sample.boardings / (sample.arrival_at - sample.previous_at).total_seconds()
                     for sample in intervals]
            value = robust_estimate(rates, "passengers/hour", "uncensored_boarding_rate_median", now,
                                    Confidence.medium if len(days) >= 2 else Confidence.low)
            censored_at = self._censored_at.get(stop_id)
            value.censored = censored_at is not None and start <= censored_at <= now
            latest = self._latest_stop.get(stop_id)
            incomplete = latest is not None and (
                latest.load_after.value is None
                or (latest.observation is not None and latest.observation.agreement == "conflict")
            )
            if incomplete:
                value = unavailable("passengers/hour", "uncensored_boarding_rate_median")
            estimates.append(DemandEstimate(
                stop_id=stop_id, direction_id=self._direction_id, window_start=start, window_end=start + WINDOW,
                passengers_per_hour=value, sample_count=len(rates),
                basis=("Свежий замер неполный или противоречивый." if incomplete else
                       "Медиана темпов посадки в сопоставимых окнах; границы по выборке."
                       if value.value is not None else "Меньше трёх интервалов с полной посадкой."),
            ))
        return estimates

    def vehicle(self, gps: GpsReading, capacity: int, second: int) -> VehicleState:
        position = gps.position_at(second)
        latest = self._latest_trip.get((gps.vehicle_id, gps.trip_id)) if gps.trip_id is not None else None
        return VehicleState(
            vehicle_id=gps.vehicle_id, trip_id=gps.trip_id, position=position,
            position_quality=Confidence.high if position else Confidence.insufficient_data,
            load=latest.load_after if latest else unavailable("passengers"),
            capacity=capacity, next_stop_id=gps.next_stop_id,
        )

    def quality(self, vehicles: list[VehicleState], now: datetime) -> Confidence:
        active = [vehicle for vehicle in vehicles if vehicle.trip_id is not None]
        recent = [item for item in self._measurements if now - WINDOW < item.arrival_at <= now]
        if recent and all(item.load_after.value is None for item in recent):
            return Confidence.low
        if any(item.observation and item.observation.agreement == "conflict" for item in recent):
            return Confidence.low
        checks = [flag for vehicle in active for flag in (vehicle.position is not None, vehicle.load.value is not None)]
        checks.extend(flag for item in recent for flag in (
            item.load_after.value is not None, item.headway_minutes.value is not None,
        ))
        if not any(checks):
            return Confidence.insufficient_data
        if all(checks):
            return Confidence.high
        return Confidence.medium if sum(checks) * 2 >= len(checks) else Confidence.low

    def capacity_alerts(self, now: datetime) -> list[Alert]:
        return [
            Alert(
                id=f"a3-capacity-{stop_id}-{trips[-1]}", kind="CAPACITY_RISK", severity="warning",
                message=("Два последовательных заполненных рейса; возможен необслуженный спрос."
                         if len(trips) == 2 else "Автобус заполнен; возможен необслуженный спрос."),
                stop_id=stop_id, evidence_ids=list(trips),
            )
            for stop_id, trips in sorted(self._full_streak.items())
            if trips and now - self._latest_stop[stop_id].arrival_at < WINDOW
        ]
