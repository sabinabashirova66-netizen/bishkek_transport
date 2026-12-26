"""Persistent simulation runs and the transactional dispatcher."""

from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from hashlib import sha256
import json
import logging
from threading import Lock
from typing import Any, Literal, overload
from uuid import UUID, uuid4, uuid5

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from apps.api.catalog import operating_limits, read_network
from apps.api.dispatch import Dispatch
from apps.api.estimator import Estimator, timestamp
from apps.api.models import (
    ComparisonRecord, ComparisonRunRecord, RouteRecord, RunEventRecord, RunMetricsRecord, RunRecord, ScenarioRecord,
)
from apps.api.multiline_recommender import Checks, Line, donor_limits, priority_block, reserve, transfer
from apps.api.observations import Observations
from apps.api.peak_eta import arrives_before_peak_end, eta_to_stop_seconds
from apps.api.policy import PolicyExecutor
from apps.api.route_geometry import RouteGeometry
from apps.api.route_priority import score
from apps.api.scenario_config import ScenarioConfig
from apps.api.recommender import Command, Fleet, OperatingLimits, Option, recommend
from apps.api.schemas import (
    Comparison, ComparisonCreate, ControlRequest, Decision, DecisionCreate, EventPage, Policy,
    CommandAvailability, DriverCommand, DriverCommandCreate, LineState, Recommendation, RecommendationList,
    Run, RunCreate, RunEvent, RunMetrics, RunStatus, Snapshot, VehicleState,
)
from apps.api.simulation import DURATION, Simulation
from apps.api.transfer_rules import donor_block, has_capacity_risk

logger = logging.getLogger(__name__)
MODEL_VERSION = "a6-v1"
SUPPORTED_MODELS = {MODEL_VERSION, "a5-v1", "a8-v1"}
TERMINAL = {RunStatus.completed, RunStatus.failed}
TRANSITIONS = {
    (RunStatus.created, "run"): RunStatus.running,
    (RunStatus.running, "run"): RunStatus.running,
    (RunStatus.running, "pause"): RunStatus.paused,
    (RunStatus.paused, "resume"): RunStatus.running,
}


class _LiveRun:
    def __init__(self, record: RunRecord) -> None:
        params = record.parameters
        config = ScenarioConfig.model_validate(params["config"])
        stops = tuple(tuple(stop) for stop in params["stops"])
        stop_ids = tuple(stop[0] for stop in stops)
        self.observations = Observations(record.id, Estimator(params["direction_id"], stop_ids))
        geometry = params["geometry"]
        trajectory = RouteGeometry(
            [tuple(point) for point in geometry["coordinates"]], [(stop[1], stop[2]) for stop in stops],
        ) if geometry is not None else None
        self.simulation = Simulation(config, stops, record.seed, self.observations, trajectory)
        self.route_id = config.route_id
        self.capacity = config.capacity
        self.transfer = config.transfer
        self.peak_end_second: int | None = getattr(config, "peak_end_second", None)
        self.max_donor_headway: int | None = getattr(self.transfer, "max_donor_headway_seconds", None)
        self.max_donor_load: float | None = getattr(self.transfer, "max_donor_load_ratio", None)
        destination_reserve = getattr(self.transfer, "destination_reserve_vehicles", None) or 0
        self.smart_transfer = self.transfer is not None and (
            any(value is not None for value in (
                self.peak_end_second, getattr(config, "cabin_wave_drop_ratio", None), self.max_donor_headway,
                self.max_donor_load, getattr(self.transfer, "return_after_normal_trips", None),
            )) or bool(getattr(self.transfer, "return_on_donor_overload", None)) or destination_reserve > 0
        )
        self.stop_ids = {self.route_id: stop_ids}
        self.transfer_stop = None
        self.lines = {config.route_id: (self.simulation, self.observations, config.cycle_minutes)}
        destination = params.get("destination")
        if self.transfer is not None and destination is not None:
            spec = self.transfer
            target_stops = tuple(tuple(stop) for stop in destination["stops"])
            self.stop_ids[spec.destination_route_id] = tuple(stop[0] for stop in target_stops)
            target_config = config.model_copy(update={
                "route_id": spec.destination_route_id, "cycle_minutes": spec.destination_cycle_minutes,
                "active_vehicles": spec.destination_vehicles, "demand_passengers_per_hour": spec.destination_demand,
                "reserve_vehicles": destination_reserve, "reserve_constraints": None, "transfer": None,
            })
            target_geometry = destination["geometry"]
            target_path = RouteGeometry(
                [tuple(point) for point in target_geometry["coordinates"]],
                [(stop[1], stop[2]) for stop in target_stops],
            ) if target_geometry is not None else None
            target_obs = Observations(
                record.id, Estimator(destination["direction_id"], tuple(stop[0] for stop in target_stops)),
                lambda second, kind, payload: self.observations.event(
                    second, kind, {**payload, "route_id": spec.destination_route_id},
                ),
            )
            target = Simulation(target_config, target_stops, record.seed + 1, target_obs, target_path,
                                vehicle_prefix="bus-32")
            self.lines[spec.destination_route_id] = (target, target_obs, target_config.cycle_minutes)
            if spec.stop_id == stop_ids[-1] == target_stops[0][0]:
                self.transfer_stop = spec.stop_id
        self.hold_stops = {
            config.route_id: frozenset(params["hold_stops"]),
        }
        if destination is not None and self.transfer is not None:
            self.hold_stops[self.transfer.destination_route_id] = frozenset(destination["hold_stops"])
        self.limits = OperatingLimits(
            stop_ids, config.capacity, config.cycle_minutes, config.planning_load_ratio,
            frozenset(params["hold_stops"]), tuple(tuple(turn) for turn in params["turnbacks"]),
            peak_end_second=config.peak_end_second,
            cabin_wave_drop_ratio=config.cabin_wave_drop_ratio,
            leg_seconds=self.simulation.leg_seconds,
        )
        self.dispatch = Dispatch(record.id, self.observations)
        self.record = Run(
            id=record.id, scenario_id=record.scenario_id, policy=Policy(record.policy), seed=record.seed,
            status=RunStatus.created, created_at=record.created_at, simulation_time=timestamp(0),
            model_version=record.model_version, config_version=record.config_version,
            manifest_hash=sha256(f'{self.simulation.manifest_hash}:{params["input_hash"]}'.encode()).hexdigest(),
            overrides=params["overrides"], observation_mode=config.observation_mode,
            fare_miss_rate=config.fare_miss_rate,
            run_mode="automatic" if record.run_mode == "automatic" else "manual",
            executed_policy=Policy(record.executed_policy) if record.executed_policy else None,
        )
        self.transition(RunStatus.created)

    def transition(self, status: RunStatus) -> None:
        self.record.status = status
        payload: dict[str, str | int | float | None] = {"status": status.value}
        if status == RunStatus.created and self.record.run_mode == "automatic" and self.record.manifest_hash:
            payload["manifest_hash"] = self.record.manifest_hash
        self.observations.event(self.simulation.second, "RUN_STATUS", payload)

    def recommendations(self) -> RecommendationList:
        second = self.simulation.second
        options = []
        if self.record.status not in TERMINAL:
            estimator = self.observations.estimator
            fleet = Fleet(
                self.simulation.deployed_count(), self.simulation.ready_reserves(),
                tuple(estimator.vehicle(gps, self.capacity, second) for gps in self.simulation.gps()),
                self.simulation.arrival_estimates(),
                self.simulation.reserve_unavailable_reason(),
            )
            options = recommend(
                self.record.id, timestamp(second), self.limits, fleet,
                estimator.full_route_measurements, estimator.segment_profile,
                road_delays=self.simulation.road_delays(),
            )
            if self.smart_transfer and self.transfer and self.transfer.destination_route_id in self.lines:
                vehicles = self.vehicles()
                source = self.observed_line(self.route_id, vehicles)
                destination = self.observed_line(self.transfer.destination_route_id, vehicles)
                move = transfer(self.record.id, timestamp(second), source, destination, self.transfer_stop,
                                self.transfer_checks(source))
                if move:
                    options.append(move)
                dispatch_reserve = reserve(self.record.id, timestamp(second), source, destination, options)
                if dispatch_reserve:
                    options = [option for option in options if option.recommendation.kind != "DISPATCH_RESERVE"]
                    options.append(dispatch_reserve)
        return self.dispatch.refresh(second, options)

    def observed_line(self, route_id: str, vehicles: list[VehicleState]) -> Line:
        simulation, observations, cycle = self.lines[route_id]
        visible = [vehicle for vehicle in vehicles if vehicle.route_id == route_id]
        deployed = simulation.deployed_count()
        priority = score(timestamp(simulation.second), self.capacity, observations.estimator.full_route_measurements,
                         self.stop_ids[route_id][-1], visible, simulation.measured_headway(),
                         cycle * 60 / deployed if deployed else None)
        return Line(route_id, cycle * 60, deployed, visible, simulation.ready_reserves(), priority)

    def transfer_checks(self, source: Line) -> Checks:
        def check_donor(vehicle: str, trip: str) -> str | None:
            return donor_block(self.simulation, vehicle, trip, self.transfer)

        def check_peak(vehicle: str) -> str | None:
            if self.peak_end_second is None:
                return None
            stops = self.stop_ids[self.route_id]
            public = next(item for item in source.vehicles if item.vehicle_id == vehicle)
            start = stops.index(public.next_stop_id) - 1 if public.next_stop_id in stops else len(stops) - 1
            eta = eta_to_stop_seconds(self.simulation, max(0, start), len(stops) - 1)
            return (
                None if arrives_before_peak_end(self.simulation.second, eta, self.peak_end_second)
                else "Автобус не успеет до спада пика."
            )

        return Checks(check_donor, check_peak)

    def schedule(self, command: Command, result: Callable[[int, bool], None]) -> bool:
        if command.kind == "TRANSFER":
            if (not self.transfer or not self.transfer_stop or self.transfer_stop != command.stop_id
                    or command.source_route_id != self.route_id
                    or command.destination_route_id != self.transfer.destination_route_id
                    or self.transfer.destination_route_id not in self.lines):
                return False
            return self.simulation.schedule_transfer(
                command, result, destination=self.lines[self.transfer.destination_route_id][0],
                minimum=self.transfer.minimum_source_vehicles,
            )
        line = self.lines.get(command.source_route_id or self.route_id)
        return line is not None and line[0].schedule_command(command, result)

    def vehicles(self) -> list[VehicleState]:
        vehicles = []
        for route_id, (simulation, observations, _) in self.lines.items():
            stopped = simulation.stopped_vehicles()
            departures = simulation.departure_times()
            hold_times = simulation.hold_departure_times()
            for gps in simulation.gps():
                vehicle = observations.estimator.vehicle(gps, self.capacity, simulation.second)
                vehicle.stopped_at_id = stopped.get(vehicle.vehicle_id)
                if self.record.status not in TERMINAL:
                    vehicle.departure_seconds = departures.get(vehicle.vehicle_id)
                    vehicle.hold_departure_seconds = hold_times.get(vehicle.vehicle_id)
                if self.transfer:
                    vehicle.route_id = route_id
                    if self.smart_transfer:
                        bus = simulation.bus(vehicle.vehicle_id)
                        vehicle.origin_route_id = bus.origin_route if bus is not None else None
                vehicles.append(vehicle)
        return vehicles

    def return_block(self, vehicle: VehicleState) -> str | None:
        if self.record.status in TERMINAL or self.record.run_mode != "manual":
            return "Приём команд по этому прогону закрыт."
        if self.transfer_stop is None:
            return "В сценарии нет согласованной точки перехода."
        if not self.smart_transfer or vehicle.origin_route_id is None:
            return "Автобус должен находиться на принимающей линии после перевода."
        route_id = vehicle.route_id or self.route_id
        origin_entry = self.lines.get(vehicle.origin_route_id)
        return self.lines[route_id][0].return_transfer_block(
            vehicle.vehicle_id, origin_entry[0] if origin_entry is not None else None,
        )

    def command_availability(self, vehicle: VehicleState, checks: Checks | None = None) -> CommandAvailability:
        blocked = "Приём команд по этому прогону закрыт."
        if self.record.status in TERMINAL or self.record.run_mode != "manual":
            return CommandAvailability(vehicle_id=vehicle.vehicle_id, hold_reason=blocked, transfer_reason=blocked)
        route_id = vehicle.route_id or self.route_id
        simulation = self.lines[route_id][0]
        hold_stop = vehicle.next_stop_id
        hold_reason = (
            simulation.hold_block(vehicle.vehicle_id, vehicle.trip_id, hold_stop)
            if hold_stop in self.hold_stops[route_id] else "Нет подходящего рейса до согласованной остановки удержания."
        )
        transfer_reason: str | None
        if self.transfer is None or self.transfer_stop is None:
            transfer_reason = "В сценарии нет согласованной точки перехода."
        elif route_id != self.route_id:
            transfer_reason = "Автобус должен находиться на исходной линии."
        else:
            transfer_reason = simulation.transfer_block(
                vehicle.vehicle_id, vehicle.trip_id, self.transfer.minimum_source_vehicles,
            )
        if transfer_reason is None and checks is not None and vehicle.trip_id is not None:
            transfer_reason = checks.donor_block(vehicle.vehicle_id, vehicle.trip_id) or checks.peak_block(vehicle.vehicle_id)
        return CommandAvailability(
            vehicle_id=vehicle.vehicle_id, hold_stop_id=hold_stop if not hold_reason else None,
            hold_reason=hold_reason, transfer_reason=transfer_reason,
            return_reason=self.return_block(vehicle) if vehicle.origin_route_id is not None else None,
        )

    def line_states(self, source: Line | None, receiving: Line | None) -> list[LineState]:
        states = []
        for route_id, (simulation, _, cycle) in self.lines.items():
            deployed = simulation.deployed_count()
            state = LineState(route_id=route_id, active_vehicle_count=simulation.active_count(),
                              target_headway_seconds=cycle * 60 / deployed if deployed else None,
                              measured_headway_seconds=simulation.measured_headway())
            line = source if route_id == self.route_id else receiving
            if line is not None:
                state.max_load_ratio = line.priority.max_load_ratio
                state.priority_score = line.priority.score
                if line is source:
                    state.donor_protected_reason = self.donor_protection(line, receiving)
            states.append(state)
        return states

    def donor_protection(self, source: Line, receiving: Line | None) -> str | None:
        if self.transfer and source.deployed <= self.transfer.minimum_source_vehicles:
            minimum = self.transfer.minimum_source_vehicles
            return f"Защита донора: на исходной линии должно остаться не менее {minimum} автобусов."
        reason = donor_limits(source, self.max_donor_headway, self.max_donor_load)
        if reason is None and has_capacity_risk(self.simulation):
            reason = "Защита донора: на исходной линии зафиксирован риск нехватки мест (CAPACITY_RISK)."
        return priority_block(source, receiving) if reason is None and receiving is not None else reason

    def snapshot(self) -> Snapshot:
        estimator = self.observations.estimator
        now = timestamp(self.simulation.second)
        vehicles = self.vehicles()
        source = self.observed_line(self.route_id, vehicles) if self.smart_transfer else None
        checks = self.transfer_checks(source) if source is not None else None
        alerts = estimator.capacity_alerts(now)
        receiving = None
        if self.smart_transfer and self.transfer and self.transfer.destination_route_id in self.lines:
            target = self.transfer.destination_route_id
            receiving = self.observed_line(target, vehicles)
            alerts.extend(self.lines[target][1].estimator.capacity_alerts(now))
        measurements = [row for _, observations, _ in self.lines.values() for row in observations.measurements]
        measurements.sort(key=lambda row: row.arrival_at)
        deployed = self.simulation.deployed_count()
        return Snapshot(
            run_id=self.record.id, sequence=self.observations.sequence, status=self.record.status,
            simulation_time=now, vehicles=vehicles,
            measurements=measurements, estimates=estimator.demand(now), alerts=alerts,
            data_quality=estimator.quality(vehicles, now),
            road_delays=[delay for simulation, _, _ in self.lines.values() for delay in simulation.road_delays()],
            route_id=self.route_id,
            target_headway_seconds=self.limits.cycle_minutes * 60 / deployed if deployed else None,
            active_vehicle_count=self.simulation.active_count(),
            available_reserve_count=len(self.simulation.ready_reserves()) if self.record.status not in TERMINAL else 0,
            driver_holds=self.dispatch.driver_holds(vehicles) if self.record.status not in TERMINAL else [],
            driver_commands=self.dispatch.driver_commands(),
            lines=self.line_states(source, receiving) if self.transfer else [],
            command_availability=[self.command_availability(vehicle, checks) for vehicle in vehicles]
            if self.transfer else [],
            transfer_stop_id=self.transfer_stop,
            transfer_destination_route_id=self.transfer.destination_route_id if self.transfer else None,
        )

    def advance(self, seconds: int) -> None:
        if self.record.status == RunStatus.created:
            self.transition(RunStatus.running)
        if self.record.status not in {RunStatus.running, RunStatus.paused}:
            raise HTTPException(409, "Шаг недоступен после завершения прогона")
        if len(self.lines) == 1:
            self.simulation.advance(seconds)
        else:
            target = min(DURATION, self.simulation.second + seconds)
            simulations = [simulation for simulation, _, _ in self.lines.values()]
            # Visit each event boundary on the shared clock. The source runs first
            # so an arriving transfer can begin service on the destination at that second.
            while self.simulation.second < target:
                boundary = min(target, *(simulation.next_event for simulation in simulations))
                for simulation in simulations:
                    simulation.advance(boundary - simulation.second)
        self.record.simulation_time = timestamp(self.simulation.second)
        if self.simulation.second == DURATION:
            self.finish_commands()
            self.transition(RunStatus.completed)
        options = self.recommendations()
        if self.record.run_mode == "automatic":
            self.policy_step(options)

    def finish_commands(self) -> None:
        for simulation, _, _ in self.lines.values():
            simulation.finish_commands()

    def send_command(self, body: DriverCommandCreate) -> tuple[Decision, bool]:
        second = self.simulation.second
        recommendation_id = str(uuid5(UUID(self.record.id), body.model_dump_json()))
        key = f"manual:{recommendation_id}"
        decision_body = DecisionCreate(recommendation_id=recommendation_id, choice="accept", actor="dispatcher")
        previous = self.dispatch.replay(key, decision_body)
        if previous is not None:
            return previous, False
        if self.transfer is None:
            raise HTTPException(409, "Ручные команды доступны в сценарии двух линий.")
        vehicles = self.vehicles()
        vehicle = next((item for item in vehicles if item.vehicle_id == body.vehicle_id), None)
        if vehicle is None or vehicle.trip_id != body.trip_id:
            raise HTTPException(409, "Выбранный автобус больше не выполняет указанный рейс.")
        holding = body.kind == "HOLD"
        returning = body.kind == "RETURN_TRANSFER"
        checks = self.transfer_checks(self.observed_line(self.route_id, vehicles)) if self.smart_transfer else None
        availability = self.command_availability(vehicle, checks)
        expected_stop = availability.hold_stop_id if holding else self.transfer_stop
        reason = (
            availability.hold_reason if holding
            else self.return_block(vehicle) if returning
            else availability.transfer_reason
        )
        if reason or expected_stop != body.stop_id:
            raise HTTPException(409, reason or "Остановка команды изменилась. Проверьте текущий рейс.")
        route_id = vehicle.route_id or self.route_id
        simulation = self.lines[route_id][0]
        target_id = None if holding else (vehicle.origin_route_id if returning else self.transfer.destination_route_id)
        command = Command(body.kind, body.vehicle_id, body.stop_id, body.trip_id, 60 if holding else 0,
                          route_id, target_id)
        recommendation_kind: Literal["HOLD", "TRANSFER"] = "HOLD" if holding else "TRANSFER"
        option = Option(Recommendation(
            id=recommendation_id, run_id=self.record.id,
            kind=recommendation_kind, status="available",
            reason=f"Автобус {body.vehicle_id}", evidence_ids=[], constraints=[],
            calculation_version="dispatch-v1", expires_at=timestamp(second) + timedelta(minutes=5),
        ), command)
        self.dispatch.register(second, option)
        if target_id is None:
            schedule: Callable[[Command, Callable[[int, bool], None]], bool] = partial(
                simulation.schedule_command, complete_hold=True,
            )
        elif returning:
            origin, _, _ = self.lines[target_id]

            def schedule_return(item: Command, result: Callable[[int, bool], None]) -> bool:
                return simulation.schedule_return_transfer(item.vehicle_id, origin, result)

            schedule = schedule_return
        else:
            destination, _, _ = self.lines[target_id]
            schedule = partial(simulation.schedule_transfer, destination=destination,
                               minimum=self.transfer.minimum_source_vehicles)

        return self.dispatch.decide(second, key, decision_body, schedule), True

    def policy_step(self, options: RecommendationList) -> None:
        second = self.simulation.second
        policy = self.record.policy
        actor = f"policy:{policy.value}"
        action, reason = PolicyExecutor.choose(policy, options.items)
        if self.record.status == RunStatus.completed:
            action, reason = None, "Прогон завершён"
        decision_id = None
        if action:
            body = DecisionCreate(recommendation_id=action.id, choice="accept", actor=actor, reason=reason)
            try:
                decision = self.dispatch.decide(second, f"{actor}:{second}", body, self.schedule)
                decision_id = decision.id
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
                reason = str(exc.detail)
        self.observations.event(second, "POLICY_STEP", {
            "actor": actor, "decision_id": decision_id, "reason": reason,
            "action": action.kind if decision_id and action else None,
        })

    def control(self, body: ControlRequest) -> None:
        status = TRANSITIONS.get((self.record.status, body.action))
        if status is None:
            raise HTTPException(409, "Действие недоступно в текущем состоянии прогона")
        if body.speed is not None:
            self.record.speed = body.speed
        if status != self.record.status:
            self.transition(status)

    def decide(self, key: str, body: DecisionCreate) -> Decision:
        self.recommendations()
        return self.dispatch.decide(self.simulation.second, key, body, self.schedule)

    @classmethod
    def restore(cls, record: RunRecord) -> "_LiveRun":
        run = cls(record)
        for operation in record.parameters["operations"]:
            run.replay(operation)
        return run

    def replay(self, operation: dict[str, Any]) -> None:
        action = operation["action"]
        if action == "advance":
            self.advance(operation["seconds"])
        elif action == "control":
            self.control(ControlRequest.model_validate(operation["body"]))
        elif action == "recommendations":
            self.recommendations()
        elif action == "decide":
            self.decide(operation["key"], DecisionCreate.model_validate(operation["body"]))
        elif action == "send_command":
            self.send_command(DriverCommandCreate.model_validate(operation["body"]))
        elif action == "acknowledge":
            self.dispatch.acknowledge(self.simulation.second, operation["decision_id"], operation["vehicle_id"])
        elif action == "fail":
            self.finish_commands()
            self.transition(RunStatus.failed)
            self.recommendations()
        else:
            raise ValueError("Неизвестная команда в истории прогона")


def require_run(session: Session, run_id: str) -> RunRecord:
    record = session.get(RunRecord, run_id)
    if record is None:
        raise HTTPException(404, "Прогон не найден")
    return record


class RunInputError(HTTPException):
    def __init__(self, field_errors: dict[str, str]) -> None:
        super().__init__(422, "Некорректные параметры сценария")
        self.field_errors = field_errors


def persist(session: Session, record: RunRecord, run: _LiveRun, after: int) -> None:
    record.status = run.record.status.value
    record.simulation_time = run.record.simulation_time
    record.manifest_hash = run.record.manifest_hash
    record.speed = run.record.speed
    session.add_all(RunEventRecord(**item.model_dump()) for item in run.observations.since(after))
    run.dispatch.persist(session, run.observations.since(after))


class RunService:
    def __init__(self) -> None:
        self._cache: OrderedDict[str, tuple[int, _LiveRun]] = OrderedDict()
        # Cache access is serialized separately from the database's per-run write lock.
        self._cache_lock = Lock()

    def _remember(self, run: _LiveRun, revision: int) -> None:
        with self._cache_lock:
            self._cache[run.record.id] = (revision, run)
            self._cache.move_to_end(run.record.id)
            if len(self._cache) > 8:
                self._cache.popitem(last=False)

    def create(self, body: RunCreate, session: Session, *, automatic: bool = False,
               experiment_group_id: str | None = None) -> Run:
        scenario = session.get(ScenarioRecord, body.scenario_id)
        if scenario is None:
            raise HTTPException(404, "Сценарий не найден")
        if not -(2**63) <= body.seed < 2**63:
            raise RunInputError({"seed": "Seed должен быть целым 64-битным числом."})
        try:
            config = ScenarioConfig.model_validate(scenario.config).apply_overrides(body.overrides)
        except ValidationError as exc:
            messages = {
                "greater_than": "Введите число больше нуля.",
                "greater_than_equal": "Введите неотрицательное число.",
                "less_than_equal": "Значение превышает допустимый максимум.",
                "int_type": "Введите целое число.",
                "float_type": "Введите число.",
                "bool_type": "Выберите состояние счётчиков.",
                "literal_error": "Выберите источник из списка.",
            }
            raise RunInputError({
                str(error["loc"][0]) if error["loc"] else "fare_miss_rate":
                    messages.get(error["type"], str(error.get("ctx", {}).get("error", "Проверьте значение.")))
                for error in exc.errors()
            }) from exc
        except ValueError as exc:
            raise HTTPException(422, "Некорректные параметры сценария") from exc
        field_errors: dict[str, str] = {}
        if config.active_vehicles + config.reserve_vehicles > 100:
            fleet_error = "На линии и в резерве может быть не более 100 автобусов суммарно."
            field_errors.update(active_vehicles=fleet_error, reserve_vehicles=fleet_error)
        if config.demand_passengers_per_hour > 20_000:
            field_errors["demand_passengers_per_hour"] = "Спрос должен быть не больше 20 000 чел./ч."
        if config.cycle_minutes > 1440:
            field_errors["cycle_minutes"] = "Время оборота должно быть не больше 1440 минут."
        if field_errors:
            raise RunInputError(field_errors)
        route_record = session.get(RouteRecord, config.route_id)
        network = read_network(session, route_record.network_id) if route_record else None
        route = next((route for route in network.routes if route.id == config.route_id), None) if network else None
        if network is None or route is None or len(route.stop_sequence) < 2:
            raise HTTPException(409, "Для сценария не загружены остановки направления")
        positions = {stop.id: stop.position for stop in network.stops}
        limits = operating_limits(session, route, config)
        inputs = {
            "config": config.manifest_parameters(), "direction_id": route.direction_id,
            "geometry": route.geometry, "hold_stops": sorted(limits.hold_stops),
            "turnbacks": limits.turnbacks,
            "stops": [(link.stop_id, positions[link.stop_id].longitude, positions[link.stop_id].latitude)
                      for link in route.stop_sequence],
        }
        if config.transfer is not None:
            destination = next((line for line in network.routes if line.id == config.transfer.destination_route_id), None)
            if destination is None or destination.id == route.id or len(destination.stop_sequence) < 2:
                raise HTTPException(409, "Для сценария не загружена принимающая линия.")
            inputs["destination"] = {
                "direction_id": destination.direction_id, "geometry": destination.geometry,
                "hold_stops": sorted(operating_limits(session, destination, config).hold_stops),
                "stops": [(link.stop_id, positions[link.stop_id].longitude, positions[link.stop_id].latitude)
                          for link in destination.stop_sequence],
            }
        digest = sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        record = RunRecord(
            id=str(uuid4()), scenario_id=body.scenario_id, policy=body.policy.value, seed=body.seed,
            status=RunStatus.created.value, created_at=datetime.now(UTC),
            model_version="a8-v1" if config.observation_mode != "door" else MODEL_VERSION,
            config_version=f"{config.version[:40]}-{digest[:24]}",
            run_mode="automatic" if automatic else body.run_mode,
            executed_policy=body.policy.value if automatic else None,
            experiment_group_id=experiment_group_id,
            parameters={**inputs, "overrides": body.overrides, "operations": [], "input_hash": digest}, speed=1,
        )
        try:
            run = _LiveRun(record)
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(409, "Геометрия направления не согласована с остановками") from exc
        session.add(record)
        session.flush()
        persist(session, record, run, 0)
        if not automatic:
            session.commit()
            self._remember(run, 0)
        return run.record.model_copy()

    @contextmanager
    def _locked_run(self, session: Session, run_id: str) -> Iterator[tuple[RunRecord, _LiveRun]]:
        # PostgreSQL takes a row lock. SQLite takes its writer lock before reading
        # parameters, avoiding stale read-to-write upgrades in concurrent workers.
        session.execute(update(RunRecord).where(RunRecord.id == run_id).values(speed=RunRecord.speed))
        record = require_run(session, run_id)
        if record.model_version not in SUPPORTED_MODELS:
            raise HTTPException(409, "Версия модели прогона недоступна")
        operations = record.parameters["operations"]
        with self._cache_lock:
            cached = self._cache.pop(run_id, None)
        if cached is not None and cached[0] == len(operations):
            run = cached[1]
        else:
            run = _LiveRun.restore(record)
        yield record, run
        revision = len(record.parameters["operations"])
        session.commit()
        self._remember(run, revision)

    @staticmethod
    def _save(
        session: Session, record: RunRecord, run: _LiveRun, after: int, operation: dict[str, Any],
    ) -> None:
        record.parameters = {**record.parameters, "operations": [*record.parameters["operations"], operation]}
        persist(session, record, run, after)

    @overload
    def advance(self, run_id: str, seconds: int, session: Session, *, automatic: Literal[False] = False) -> Snapshot: ...

    @overload
    def advance(self, run_id: str, seconds: int, session: Session, *, automatic: Literal[True]) -> None: ...

    def advance(self, run_id: str, seconds: int, session: Session, *, automatic: bool = False) -> Snapshot | None:
        with self._locked_run(session, run_id) as (record, run):
            if automatic != (run.record.run_mode == "automatic"):
                raise HTTPException(409, "Автоматический прогон управляется экспериментом")
            if automatic and run.record.status in TERMINAL:
                return None
            after = run.observations.sequence
            try:
                run.advance(seconds)
            except HTTPException:
                raise
            except Exception:
                logger.exception("Ошибка симуляции прогона %s", run_id)
                restored = _LiveRun.restore(record)
                restored.replay({"action": "fail"})
                self._save(session, record, restored, after, {"action": "fail"})
                session.commit()
                raise HTTPException(500, "Ошибка симуляции. Прогон завершился с ошибкой")
            self._save(session, record, run, after, {"action": "advance", "seconds": seconds})
            estimates = run.observations.estimator.demand(run.record.simulation_time or timestamp(0))
            current = {item["stop_id"]: item for item in record.demand_estimates or []}
            current.update((item.stop_id, item.model_dump(mode="json")) for item in estimates
                           if item.passengers_per_hour.value is not None and not item.passengers_per_hour.censored)
            if current:
                record.demand_estimates = list(current.values())
            if run.record.status == RunStatus.completed:
                other_lines = (simulation for simulation, _, _ in run.lines.values() if simulation is not run.simulation)
                metrics = run.simulation.metrics(run_id, datetime.now(UTC), run.dispatch.rejection_count(), *other_lines)
                session.add(RunMetricsRecord(**metrics.model_dump()))
            return None if automatic else run.snapshot()

    def control(self, run_id: str, body: ControlRequest, session: Session) -> Run:
        with self._locked_run(session, run_id) as (record, run):
            if run.record.run_mode == "automatic":
                raise HTTPException(409, "Автоматический прогон управляется экспериментом")
            after = run.observations.sequence
            previous_speed = run.record.speed
            run.control(body)
            if run.observations.sequence != after or run.record.speed != previous_speed:
                self._save(session, record, run, after, {"action": "control", "body": body.model_dump()})
            return run.record.model_copy()

    def snapshot(self, run_id: str, session: Session) -> Snapshot:
        record = require_run(session, run_id)
        with self._cache_lock:
            cached = self._cache.get(run_id)
            if cached and cached[0] == len(record.parameters["operations"]):
                return cached[1].snapshot()
        return _LiveRun.restore(record).snapshot()

    def recommendations(self, run_id: str, session: Session) -> RecommendationList:
        record = require_run(session, run_id)
        return _LiveRun.restore(record).recommendations()

    def decide(self, run_id: str, key: str, body: DecisionCreate, session: Session) -> Decision:
        if not key.strip() or len(key) > 200 or len(body.actor) > 200:
            raise HTTPException(422, "Проверьте ключ идемпотентности и имя диспетчера: максимум 200 символов")
        with self._locked_run(session, run_id) as (record, run):
            if run.record.run_mode == "automatic":
                raise HTTPException(409, "Решения автоматического прогона принимает политика")
            replay = run.dispatch.replay(key, body)
            if replay is not None:
                return replay
            after = run.observations.sequence
            result = run.decide(key, body)
            self._save(session, record, run, after, {"action": "decide", "key": key, "body": body.model_dump()})
            return result

    def send_command(self, run_id: str, body: DriverCommandCreate, session: Session) -> Decision:
        with self._locked_run(session, run_id) as (record, run):
            after = run.observations.sequence
            result, created = run.send_command(body)
            if created:
                self._save(session, record, run, after, {"action": "send_command", "body": body.model_dump()})
            return result

    def acknowledge(self, run_id: str, decision_id: str, vehicle_id: str, session: Session) -> DriverCommand:
        with self._locked_run(session, run_id) as (record, run):
            after = run.observations.sequence
            command, created = run.dispatch.acknowledge(run.simulation.second, decision_id, vehicle_id)
            if created:
                self._save(session, record, run, after, {
                    "action": "acknowledge", "decision_id": decision_id, "vehicle_id": vehicle_id,
                })
            return command

    def events(self, run_id: str, after: int, limit: int, session: Session) -> EventPage:
        require_run(session, run_id)
        rows = session.scalars(select(RunEventRecord).where(
            RunEventRecord.run_id == run_id, RunEventRecord.sequence > after,
        ).order_by(RunEventRecord.sequence).limit(limit + 1)).all()
        items = [RunEvent.model_validate(row, from_attributes=True) for row in rows[:limit]]
        return EventPage(items=items, next_after=items[-1].sequence if len(rows) > limit else None)

    def metrics(self, run_id: str, session: Session) -> RunMetrics:
        record = require_run(session, run_id)
        row = session.get(RunMetricsRecord, run_id)
        if record.status != RunStatus.completed.value or row is None:
            raise HTTPException(409, "Метрики доступны после завершения прогона")
        return RunMetrics.model_validate(row, from_attributes=True)

    def comparison(self, body: ComparisonCreate, session: Session, *, commit: bool = True) -> Comparison:
        if len(body.run_ids) != len(Policy) or len(set(body.run_ids)) != len(Policy):
            raise HTTPException(422, "Для сравнения нужны три разных прогона")
        runs = [require_run(session, run_id) for run_id in body.run_ids]
        results = [self.metrics(run.id, session) for run in runs]
        first = runs[0]
        manifest = first.manifest_hash
        if not manifest or any(
            (run.scenario_id, run.seed, run.manifest_hash, run.model_version, run.run_mode)
            != (first.scenario_id, first.seed, manifest, first.model_version, first.run_mode) for run in runs
        ):
            raise HTTPException(409, "Для сравнения должны совпадать сценарий, seed, manifest_hash и версия модели")
        if {run.policy for run in runs} != {policy.value for policy in Policy}:
            raise HTTPException(409, "Нужен один прогон каждой политики: FIXED, HEADWAY и CAPACITY_AWARE")
        row = ComparisonRecord(
            id=str(uuid4()), scenario_id=first.scenario_id, seed=first.seed,
            manifest_hash=manifest, created_at=datetime.now(UTC),
        )
        session.add(row)
        session.flush()
        session.add_all(ComparisonRunRecord(comparison_id=row.id, run_id=run.id) for run in runs)
        result = Comparison(
            id=row.id, scenario_id=row.scenario_id, seed=row.seed, manifest_hash=manifest,
            comparable=True, runs=results, run_mode="automatic" if first.run_mode == "automatic" else "manual",
        )
        if commit:
            session.commit()
        return result
