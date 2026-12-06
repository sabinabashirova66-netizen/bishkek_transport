"""Adapt aggregate sensor readings and publish the observed event log."""

from apps.api.estimator import Estimator, GpsReading, StopReading, timestamp
from apps.api.schemas import EventPage, RunEvent, StopMeasurement


class Observations:
    def __init__(self, run_id: str, estimator: Estimator | None = None) -> None:
        self._run_id = run_id
        self._events: list[RunEvent] = []
        self.estimator = estimator if estimator is not None else Estimator()
        self._gps: dict[str, GpsReading] = {}

    @property
    def sequence(self) -> int:
        return len(self._events)

    @property
    def measurements(self) -> list[StopMeasurement]:
        return self.estimator.measurements

    def event(self, second: int, kind: str, payload: dict[str, str | int | float | None]) -> None:
        self._events.append(RunEvent(
            sequence=self.sequence + 1, run_id=self._run_id, occurred_at=timestamp(second),
            kind=kind, payload=payload,
        ))

    def since(self, after: int) -> list[RunEvent]:
        return self._events[after:]

    def page(self, after: int, limit: int) -> EventPage:
        items = self._events[after:after + limit]
        return EventPage(items=items, next_after=items[-1].sequence if after + limit < self.sequence else None)


    def stop(self, reading: StopReading) -> None:
        measurement = self.estimator.stop(reading, self._gps.get(reading.vehicle_id))
        if measurement is None:
            return
        context = {"vehicle_id": reading.vehicle_id, "trip_id": reading.trip_id, "stop_id": reading.stop_id}
        for kind, counter in (("ALIGHT", measurement.alightings), ("BOARD", measurement.boardings)):
            count = int(counter.value) if counter.value is not None else None
            self.event(reading.second, kind, {**context, "count": count, "source": "simulated_door_counters"})

    def gps_event(self, second: int, reading: GpsReading) -> None:
        self._gps[reading.vehicle_id] = reading
        position = reading.position_at(second)
        if reading.trip_id is not None and position is not None:
            self.event(second, "GPS", {
                "vehicle_id": reading.vehicle_id, "trip_id": reading.trip_id,
                "longitude": position.longitude, "latitude": position.latitude, "source": "simulated_GPS",
            })
