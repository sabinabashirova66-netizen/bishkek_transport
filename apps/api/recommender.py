"""Evaluate alternatives using public aggregate observations and fleet readiness."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import ceil
from statistics import mean, median, pvariance
from typing import Literal

from apps.api.cabin_wave import is_transient_wave_measurements
from apps.api.estimator import START, SegmentLoad, window_start
from apps.api.peak_eta import arrives_before_peak_end, eta_to_stop_seconds_from_data
from apps.api.schemas import (
    Confidence, DataValue, Forecast, Recommendation, RoadDelay, StopMeasurement, ValueStatus, VehicleState,
)

CALCULATION_VERSION = "a4-v1"
TTL = timedelta(minutes=5)
HOLD_LIMIT_SECONDS = 90
ALERT_RATIO = 0.90
Action = Literal["NO_ACTION", "HOLD", "DISPATCH_RESERVE", "PLAN_FREQUENCY_CHANGE", "SHORT_TURN", "PLAN_FEEDER"]


@dataclass(frozen=True)
class OperatingLimits:
    stops: tuple[str, ...]
    capacity: int
    cycle_minutes: int
    planning_ratio: float
    hold_stops: frozenset[str] = frozenset()
    # Explicitly approved intermediate stops, with confirmed return time in seconds.
    turnbacks: tuple[tuple[str, int], ...] = ()
    peak_end_second: int | None = None
    cabin_wave_drop_ratio: float | None = None
    leg_seconds: int | None = None


@dataclass(frozen=True)
class Fleet:
    deployed: int
    ready: tuple[str, ...]
    vehicles: tuple[VehicleState, ...]
    arrivals: tuple[tuple[str, datetime], ...] = ()
    reserve_unavailable_reason: str | None = None


@dataclass(frozen=True)
class Command:
    kind: Literal["HOLD", "DISPATCH_RESERVE", "SHORT_TURN", "TRANSFER", "RETURN_TRANSFER"]
    vehicle_id: str
    stop_id: str | None = None
    trip_id: str | None = None
    seconds: int = 0
    source_route_id: str | None = None
    destination_route_id: str | None = None


@dataclass(frozen=True)
class Option:
    recommendation: Recommendation
    command: Command | None = None


def estimate(value: float | None, unit: str, source: str, *, censored: bool = False) -> DataValue:
    return DataValue(
        value=value, unit=unit, source=source, censored=censored,
        status=ValueStatus.estimated if value is not None else ValueStatus.unavailable,
        confidence=Confidence.low if value is not None else Confidence.insufficient_data,
    )


def recommend(
    run_id: str, now: datetime, limits: OperatingLimits, fleet: Fleet,
    measurements: list[StopMeasurement], profiles: list[SegmentLoad],
    *, road_delays: Sequence[RoadDelay] = (),
) -> list[Option]:
    groups: dict[str, list[StopMeasurement]] = defaultdict(list)
    for item in measurements:
        if now - timedelta(minutes=30) < item.arrival_at <= now and item.stop_id in limits.stops[:-1]:
            groups[item.stop_id].append(item)
    for items in groups.values():
        items.sort(key=lambda item: item.arrival_at)

    nominal = limits.cycle_minutes / fleet.deployed
    recent = {
        stop: [item for item in items if now - timedelta(minutes=15) < item.arrival_at][-5:]
        for stop, items in groups.items()
    }
    intervals = {
        stop: [item.headway_minutes.value for item in items
               if item.headway_minutes.value is not None and item.headway_minutes.value > 0]
        for stop, items in recent.items()
    }
    sustained = {}
    for stop, items in groups.items():
        streak = items[-2:]
        if (len(streak) == 2 and streak[-1] in recent[stop]
                and len({item.trip_id for item in streak}) == 2
                and all(item.load_after.value is not None
                        and item.load_after.value >= ALERT_RATIO * limits.capacity for item in streak)
                and any(item.boardings.censored for item in streak)):
            sustained[stop] = streak
    recurrent = any(len({window_start(item.arrival_at) for item in items
                         if item.load_after.value is not None
                         and item.load_after.value >= ALERT_RATIO * limits.capacity}) >= 2
                    for stop, items in groups.items() if stop in sustained)
    irregular = {
        stop: values for stop, values in intervals.items()
        if len(values) >= 3 and len(values) == len(recent[stop])
        and min(values) <= 0.65 * nominal and max(values) >= 1.35 * nominal
    }
    missing = any(
        len(intervals.get(stop, [])) < 3 or any(
            item.load_after.value is None or item.headway_minutes.value is None
            or item.headway_minutes.value <= 0 for item in recent.get(stop, [])
        ) for stop in limits.stops[:-1]
    )
    conflict = any(item.observation and item.observation.agreement == "conflict"
                   for items in recent.values() for item in items)
    full = any(item.boardings.censored for items in recent.values() for item in items)
    risk = ("Устойчивый риск нехватки мест подтверждён в нескольких окнах." if recurrent else
            "Повторная высокая загрузка и ограниченная посадка; проверяем устойчивость по окнам." if sustained else
            "Замечена ограниченная посадка." if full else "Повторный дефицит мест не наблюдался.")
    diagnosis = " ".join((
        "Обнаружен сбой интервала." if irregular else "Сбой интервала не подтверждён.",
        risk,
        "Данных для полной диагностики недостаточно." if missing else "Есть свежие интервалы и замеры загрузки.",
    ))
    focus = next(iter(sustained or irregular), limits.stops[0])
    observed = intervals.get(focus, [])
    headway = median(observed) if len(observed) >= 3 and len(observed) == len(recent[focus]) else None
    latest_profiles = [item for item in profiles if item.from_stop_id == focus
                       and item.load_ratio.observed_at is not None
                       and now - timedelta(minutes=15) < item.load_ratio.observed_at <= now]
    load = latest_profiles[-1].load_ratio.value if latest_profiles else None

    # A full visit and the next visit may both be affected by passengers left behind.
    eligible = set()
    for items in groups.values():
        for previous, item in zip(items, items[1:]):
            if (window_start(previous.arrival_at) == window_start(item.arrival_at) == window_start(now)
                    and previous.load_after.value is not None and not previous.boardings.censored
                    and not item.boardings.censored):
                eligible.add((item.stop_id, item.trip_id))
    rates: dict[str, list[float]] = defaultdict(list)
    for segment in profiles:
        flow = segment.observed_flow
        if ((segment.from_stop_id, segment.trip_id) in eligible and flow.value is not None
                and flow.value >= 0 and not flow.censored):
            rates[segment.from_stop_id].append(flow.value)
    demand = None
    if not missing and not full and not conflict and all(len(rates[stop]) >= 3 for stop in limits.stops[:-1]):
        demand = max(median(rates[stop]) for stop in limits.stops[:-1])
    h_cap = 60 * limits.planning_ratio * limits.capacity / demand if demand else None
    required = ceil(limits.cycle_minutes / h_cap) if h_cap else None
    planning = (
        f"D_max ≈ {demand:.1f} чел./ч, H_cap ≈ {h_cap:.2f} мин, N_req = {required}, "
        f"дополнительно {max(0, required - fleet.deployed)} машин при равномерном выпуске."
        if demand and h_cap and required is not None else
        "Для расчёта дополнительных автобусов нужна положительная оценка потока по всем участкам без цензурирования."
    )
    evidence = list(dict.fromkeys(item.trip_id for items in recent.values() for item in items))
    ready = f"Готовых резервных машин: {len(fleet.ready)}."
    uncertainty = "Прогноз ориентировочный. Несколько наблюдений одного прогона; вероятность переполнения не оценена."

    def option(
        kind: Action, reason: str, constraints: list[str], *, interval: float | None = headway,
        ratio: float | None = load, delay: float | None = 0, unavailable: str | None = None,
        command: Command | None = None,
    ) -> Option:
        return Option(Recommendation(
            id="", run_id=run_id, kind=kind, status="unavailable" if unavailable else "available",
            reason=reason, evidence_ids=evidence, unavailable_reason=unavailable,
            constraints=[ready, *constraints, uncertainty],
            forecast=None if unavailable else Forecast(
                headway_minutes=estimate(interval, "minutes", "a4_headway"),
                load_ratio=estimate(ratio, "ratio", "a4_load", censored=full and kind == "NO_ACTION"),
                capacity_risk=estimate(None, "probability", "a4_risk"),
                in_vehicle_delay_minutes=estimate(delay, "minutes", "a4_action_delay"),
            ),
            calculation_version=CALCULATION_VERSION, expires_at=now + TTL,
        ), command)

    wait = []
    if headway is not None and not missing and not full and not sustained:
        wait = [f"Оценка среднего ожидания на {focus}: "
                f"{mean(observed) / 2 + pvariance(observed) / (2 * mean(observed)):.1f} мин при случайном прибытии без отказов в посадке."]
    options = [option("NO_ACTION", diagnosis, ["Текущие рейсы сохраняются.", *wait])]
    hold = None
    hold_forecast = None
    arrivals = dict(fleet.arrivals)
    if not (sustained or full or missing):
        for vehicle in fleet.vehicles:
            next_stop = vehicle.next_stop_id
            eta = arrivals.get(vehicle.vehicle_id)
            if (next_stop is None or next_stop not in limits.hold_stops or next_stop not in irregular
                    or eta is None or vehicle.trip_id is None or vehicle.position is None
                    or vehicle.load.value is None or vehicle.load.value >= ALERT_RATIO * limits.capacity):
                continue
            gap = (eta - recent[next_stop][-1].arrival_at).total_seconds() / 60
            if now < eta and 0 < gap <= 0.65 * nominal:
                delay_seconds = min(HOLD_LIMIT_SECONDS, int(60 * (nominal - gap)))
                hold = Command("HOLD", vehicle.vehicle_id, next_stop, vehicle.trip_id, delay_seconds)
                hold_forecast = gap + delay_seconds / 60
                break
    options.append(option(
        "HOLD", "Удержание для выравнивания короткого интервала.",
        ["Только на разрешённой остановке и до 90 секунд. Следующий интервал может сократиться.",
         "Прогноз интервала отправления предполагает одинаковое время посадки. Загрузка после посадки неизвестна.",
         "Риск переполнения следует проверить на следующем рейсе; вместимость линии прежняя."],
        interval=hold_forecast, ratio=None, delay=hold.seconds / 60 if hold else None,
        unavailable=("Удержание исключено при риске нехватки мест." if sustained or full else
                     "Нет подтверждённого короткого интервала, подходящего рейса или разрешённой остановки.")
        if hold is None else None, command=hold,
    ))
    reserve = fleet.ready[0] if fleet.ready else None
    new_interval = limits.cycle_minutes / (fleet.deployed + 1)
    reserve_reason = (
        (fleet.reserve_unavailable_reason or "Нет готовой резервной машины.") if not reserve else
        "Для пробного выпуска нужен повторный риск нехватки мест." if not sustained else None
    )
    if reserve_reason is None and all(
        is_transient_wave_measurements(
            limits.stops, limits.capacity, now, limits.cabin_wave_drop_ratio, measurements, stop,
        )
        for stop in sustained
    ):
        reserve_reason = "Волна салона: ожидается массовая высадка на следующей остановке без перегруза до неё."
    if reserve_reason is None and limits.peak_end_second is not None:
        legs = max(1, len(limits.stops) - 1)
        leg_seconds = (
            limits.leg_seconds if limits.leg_seconds is not None
            else max(1, (limits.cycle_minutes * 60) // (2 * legs))
        )
        focus_index = limits.stops.index(focus) if focus in limits.stops else 0
        eta_seconds = eta_to_stop_seconds_from_data(limits.stops, leg_seconds, road_delays, measurements, 0, focus_index)
        now_second = int((now - START).total_seconds())
        if not arrives_before_peak_end(now_second, eta_seconds, limits.peak_end_second):
            reserve_reason = "Резервный автобус не успеет доехать до проблемного участка до спада пика."
    options.append(option(
        "DISPATCH_RESERVE", risk, ["Занимает одну машину до конца прогона. Действующие рейсы сохраняются.",
                                  "При равномерном выпуске риск может снизиться; фактические интервалы зависят от выпуска."],
        interval=new_interval, ratio=min(1.0, demand * new_interval / (60 * limits.capacity)) if demand is not None else None,
        unavailable=reserve_reason,
        command=Command("DISPATCH_RESERVE", reserve) if reserve and reserve_reason is None else None,
    ))
    plan_interval = limits.cycle_minutes / max(fleet.deployed, required) if required else None
    options.append(option(
        "PLAN_FREQUENCY_CHANGE", "Рассмотреть изменение плановой частоты; проверить снижение риска на контрольном прогоне.",
        [planning, "Оценка для одинаковых автобусов. Проверить парк, смены, оборот и влияние на другие линии."],
        interval=plan_interval, ratio=(min(1.0, demand * plan_interval / (60 * limits.capacity))
                                      if demand and plan_interval else None), delay=0,
    ))
    turn = next(((stop, seconds) for stop, seconds in limits.turnbacks
                 if stop in limits.stops[1:-1] and seconds > 0
                 and sustained and limits.stops.index(stop) > limits.stops.index(focus)), None)
    origin_visits = recent.get(limits.stops[0], [])
    short_gap = None
    if origin_visits and origin_visits[-1].headway_minutes.observed_at is not None:
        short_gap = (now + timedelta(seconds=1) - origin_visits[-1].arrival_at).total_seconds() / 60
    options.append(option(
        "SHORT_TURN", risk, ["Один дополнительный укороченный рейс из резерва. Дальние остановки сохраняют полные рейсы.",
                            "Интервал указан от последнего прибытия полного рейса на начальную остановку.",
                            "Риск на общем участке может снизиться; эффект зависит от пунктов назначения."],
        interval=short_gap, ratio=None, unavailable=(
            "Нет подтверждённого разрешённого разворота после проблемного участка."
            if not turn else (fleet.reserve_unavailable_reason or "Для сохранения дальних рейсов нужна готовая резервная машина.")
            if not reserve else None
        ), command=Command("SHORT_TURN", reserve, turn[0], seconds=turn[1]) if reserve and turn else None,
    ))
    options.append(option(
        "PLAN_FEEDER", "Сравнить подвозящий маршрут в отдельном аналитическом сценарии.",
        ["Нужны подтверждённые пересадки, расписание и ресурсы. Возможны дополнительные ожидание и пересадки.",
         "Эффект для основного маршрута зависит от числа пересаживающихся пассажиров.",
         "Расход машин и эффект для других рейсов оцениваются при проектировании расписания."],
        interval=None, ratio=None, delay=None,
        unavailable="Недостаточно пригодных оценок пассажиропотока по участкам." if not demand else None,
    ))
    return options
