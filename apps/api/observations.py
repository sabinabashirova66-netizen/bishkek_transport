"""Convert aggregate door counters and GPS readings to public v1 observations."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from apps.api.schemas import (
    Confidence, DataValue, EventPage, Position, RunEvent, StopMeasurement,
    ValueStatus, VehicleState,
)

START = datetime(2026, 12, 5, 1, tzinfo=UTC)


def timestamp(second: int) -> datetime:
    return START + timedelta(seconds=second)


@dataclass(frozen=True)
class StopReading:
    second: int
    vehicle_id: str
    trip_id: str
    stop_id: str
    alighted: int
    boarded: int
    capacity: int
    terminal: bool


@dataclass(frozen=True)
class GpsReading:
    vehicle_id: str
    trip_id: str | None
    longitude: float | None
    latitude: float | None
    next_stop_id: str | None


def measured(value: float, unit: str, source: str, second: int, *, censored: bool = False) -> DataValue:
    return DataValue(value=value, unit=unit, status=ValueStatus.measured, confidence=Confidence.high,
                     source=source, observed_at=timestamp(second), censored=censored)


def unavailable(unit: str) -> DataValue:
    return DataValue(unit=unit, status=ValueStatus.unavailable, confidence=Confidence.insufficient_data)


class Observations:
    def __init__(self, run_id: str) -> None:
        self._run_id = run_id
        self._events: list[RunEvent] = []
        self._measurements: list[StopMeasurement] = []
        self._load: dict[str, DataValue] = {}
        self._last_arrival: dict[str, int] = {}

    @property
    def sequence(self) -> int:
        return len(self._events)

    @property
    def measurements(self) -> list[StopMeasurement]:
        return self._measurements.copy()

    def event(self, second: int, kind: str, payload: dict[str, str | int | float]) -> None:
        self._events.append(RunEvent(
            sequence=self.sequence + 1, run_id=self._run_id, occurred_at=timestamp(second),
            kind=kind, payload=payload,
        ))

    def page(self, after: int, limit: int) -> EventPage:
        items = self._events[after:after + limit]
        return EventPage(items=items, next_after=items[-1].sequence if after + limit < self.sequence else None)

    def stop(self, reading: StopReading) -> None:
        context: dict[str, str | int | float] = {
            "vehicle_id": reading.vehicle_id, "trip_id": reading.trip_id, "stop_id": reading.stop_id,
        }
        for kind, value in (("ALIGHT", reading.alighted), ("BOARD", reading.boarded)):
            self.event(reading.second, kind, {**context, "count": value, "source": "simulated_door_counters"})
        previous_load = self._load.get(reading.vehicle_id)
        before = previous_load.value if previous_load and previous_load.value is not None else 0
        load = measured(before - reading.alighted + reading.boarded, "passengers",
                        "derived_from_simulated_counters", reading.second)
        self._load[reading.vehicle_id] = load
        previous = self._last_arrival.get(reading.stop_id)
        self._last_arrival[reading.stop_id] = reading.second
        self._measurements.append(StopMeasurement(
            vehicle_id=reading.vehicle_id, trip_id=reading.trip_id, stop_id=reading.stop_id,
            arrival_at=timestamp(reading.second),
            boardings=measured(reading.boarded, "passengers", "simulated_door_counters", reading.second,
                               censored=not reading.terminal and load.value == reading.capacity),
            alightings=measured(reading.alighted, "passengers", "simulated_door_counters", reading.second),
            load_after=load,
            headway_minutes=unavailable("minutes") if previous is None else measured(
                (reading.second - previous) / 60, "minutes", "simulated_GPS", reading.second),
        ))

    def gps_event(self, second: int, reading: GpsReading) -> None:
        if reading.trip_id is not None and reading.longitude is not None and reading.latitude is not None:
            self.event(second, "GPS", {
                "vehicle_id": reading.vehicle_id, "trip_id": reading.trip_id,
                "longitude": reading.longitude, "latitude": reading.latitude, "source": "simulated_GPS",
            })

    def vehicle(self, reading: GpsReading, capacity: int) -> VehicleState:
        position = None
        if reading.longitude is not None and reading.latitude is not None:
            position = Position(longitude=reading.longitude, latitude=reading.latitude)
        return VehicleState(
            vehicle_id=reading.vehicle_id, trip_id=reading.trip_id, position=position,
            position_quality=Confidence.high if position else Confidence.insufficient_data,
            load=self._load.get(reading.vehicle_id) or unavailable("passengers"),
            capacity=capacity, next_stop_id=reading.next_stop_id,
        )
