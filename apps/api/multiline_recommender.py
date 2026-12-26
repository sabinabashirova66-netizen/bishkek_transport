"""Recommend a transfer between connected lines with observed capacity risk."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from apps.api.recommender import Command, Option, estimate
from apps.api.route_priority import Priority
from apps.api.schemas import Forecast, Recommendation, VehicleState


@dataclass(frozen=True)
class Line:
    route: str
    cycle_seconds: int
    deployed: int
    vehicles: list[VehicleState]
    ready_reserves: tuple[str, ...]
    priority: Priority


@dataclass(frozen=True)
class Checks:
    donor_block: Callable[[str, str], str | None]
    peak_block: Callable[[str], str | None]


def priority_text(source: Line, destination: Line) -> str:
    return (f"Приоритет по наблюдениям: {source.route} {source.priority.score:.2f}, "
            f"{destination.route} {destination.priority.score:.2f}.")


def transfer(run_id: str, now: datetime, source: Line, destination: Line, stop: str | None,
             checks: Checks) -> Option | None:
    if not destination.priority.sustained:
        return None
    constraints = [priority_text(source, destination)]
    source_minutes = source.cycle_seconds / (60 * (source.deployed - 1)) if source.deployed > 1 else None
    destination_minutes = destination.cycle_seconds / (60 * (destination.deployed + 1))
    if source_minutes is not None:
        constraints.append(f"После перевода интервал {source.route} ≈ {source_minutes:.2f} мин.")
    constraints.append(f"После перевода интервал {destination.route} ≈ {destination_minutes:.2f} мин.")
    command = None
    if stop is None:
        block: str | None = "В сценарии нет согласованной точки перехода."
    elif destination.ready_reserves:
        block = "На принимающей линии есть готовый резерв."
    else:
        block = priority_block(source, destination)
    if block is None:
        block = "Нет подходящего автобуса на рейсе исходной линии."
        for vehicle in source.vehicles:
            if not vehicle.trip_id:
                continue
            block = checks.donor_block(vehicle.vehicle_id, vehicle.trip_id) or checks.peak_block(vehicle.vehicle_id)
            if block is None:
                command = Command("TRANSFER", vehicle.vehicle_id, stop, vehicle.trip_id,
                                  source_route_id=source.route, destination_route_id=destination.route)
                break
    destination_headway = estimate(destination_minutes, "minutes", "multiline_headway")
    return Option(Recommendation(
        id="", run_id=run_id, kind="TRANSFER", status="available" if command else "unavailable",
        reason=f"Повторный риск нехватки мест на линии {destination.route}.",
        evidence_ids=list(destination.priority.evidence_ids), constraints=constraints, unavailable_reason=block,
        calculation_version="multiline-v1", expires_at=now + timedelta(minutes=5),
        forecast=Forecast(
            headway_minutes=destination_headway,
            source_headway_minutes=estimate(source_minutes, "minutes", "multiline_headway")
            if source_minutes is not None else None,
            destination_headway_minutes=destination_headway,
        ),
    ), command)


def reserve(run_id: str, now: datetime, source: Line, destination: Line, options: list[Option]) -> Option | None:
    if not destination.priority.needs_vehicle or not destination.ready_reserves:
        return None
    source_can_dispatch = any(option.recommendation.kind == "DISPATCH_RESERVE"
                              and option.recommendation.status == "available" for option in options)
    if source_can_dispatch and source.priority.score >= destination.priority.score:
        return None
    command = Command("DISPATCH_RESERVE", destination.ready_reserves[0], source_route_id=destination.route)
    minutes = destination.cycle_seconds / (60 * (destination.deployed + 1))
    return Option(Recommendation(
        id="", run_id=run_id, kind="DISPATCH_RESERVE", status="available",
        reason=f"Готовый резерв на линии {destination.route}.", evidence_ids=list(destination.priority.evidence_ids),
        constraints=[priority_text(source, destination)], calculation_version="multiline-v1",
        expires_at=now + timedelta(minutes=5),
        forecast=Forecast(headway_minutes=estimate(minutes, "minutes", "multiline_headway")),
    ), command)


def priority_block(source: Line, destination: Line) -> str | None:
    if (destination.priority.sustained and source.priority.needs_vehicle
            and source.priority.score >= destination.priority.score):
        return "Защита донора: исходная линия тоже нуждается в автобусе и имеет не меньший приоритет."
    return None


def donor_limits(source: Line, max_headway: int | None, max_load: float | None) -> str | None:
    if max_headway is not None and (source.deployed <= 1 or source.cycle_seconds / (source.deployed - 1) > max_headway):
        return "Защита донора: интервал исходной линии после перевода превысит допустимый."
    load = source.priority.max_load_ratio
    if max_load is not None and load is not None and load > max_load:
        return "Защита донора: загрузка исходной линии превысила допустимую."
    return None
