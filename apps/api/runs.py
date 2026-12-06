"""Run lifecycle and serialization of operations within the A2 API process."""

from datetime import UTC, datetime
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

from apps.api.catalog import operating_limits, read_network
from apps.api.dispatch import Dispatch
from apps.api.estimator import Estimator, timestamp
from apps.api.models import ScenarioRecord
from apps.api.observations import Observations
from apps.api.scenario_config import ScenarioConfig
from apps.api.recommender import Fleet, OperatingLimits, recommend
from apps.api.schemas import (
    ControlRequest, Decision, DecisionCreate, EventPage, RecommendationList, Run, RunCreate, RunStatus, Snapshot,
)
from apps.api.simulation import DURATION, Simulation

MODEL_VERSION = "a4-v1"


class _LiveRun:
    def __init__(
        self, body: RunCreate, config: ScenarioConfig,
        stops: tuple[tuple[str, float, float], ...], direction_id: str, limits: OperatingLimits,
    ) -> None:
        run_id = str(uuid4())
        estimator = Estimator(direction_id, tuple(stop[0] for stop in stops))
        self.observations = Observations(run_id, estimator)
        self.simulation = Simulation(config, stops, body.seed, self.observations)
        self.capacity = config.capacity
        self.limits = limits
        self.dispatch = Dispatch(run_id, self.observations)
        self.record = Run(
            id=run_id, scenario_id=body.scenario_id, policy=body.policy, seed=body.seed,
            status=RunStatus.created, created_at=datetime.now(UTC), simulation_time=timestamp(0),
            model_version=MODEL_VERSION, config_version=config.version,
            manifest_hash=self.simulation.manifest_hash, overrides=body.overrides,
        )
        self.transition(RunStatus.created)

    def transition(self, status: RunStatus) -> None:
        self.record.status = status
        self.observations.event(self.simulation.second, "RUN_STATUS", {"status": status.value})

    def recommendations(self) -> RecommendationList:
        second = self.simulation.second
        options = []
        if self.record.status in (RunStatus.created, RunStatus.running, RunStatus.paused):
            estimator = self.observations.estimator
            fleet = Fleet(
                self.simulation.deployed_count(), self.simulation.ready_reserves(),
                tuple(estimator.vehicle(gps, self.capacity, second) for gps in self.simulation.gps()),
                self.simulation.arrival_estimates(),
            )
            options = recommend(
                self.record.id, timestamp(second), self.limits, fleet,
                estimator.full_route_measurements, estimator.segment_profile,
            )
        return self.dispatch.refresh(second, options)

    def snapshot(self) -> Snapshot:
        estimator = self.observations.estimator
        now = timestamp(self.simulation.second)
        vehicles = [estimator.vehicle(gps, self.capacity, self.simulation.second) for gps in self.simulation.gps()]
        return Snapshot(
            run_id=self.record.id, sequence=self.observations.sequence, status=self.record.status,
            simulation_time=now, vehicles=vehicles,
            measurements=estimator.measurements, estimates=estimator.demand(now), alerts=estimator.capacity_alerts(now),
            data_quality=estimator.quality(vehicles, now),
        )


class RunService:
    def __init__(self) -> None:
        self._runs: dict[str, _LiveRun] = {}
        self._lock = Lock()

    def create(self, body: RunCreate, session: Session) -> Run:
        scenario = session.get(ScenarioRecord, body.scenario_id)
        if scenario is None:
            raise HTTPException(404, "Сценарий не найден")
        allowed = set(ScenarioConfig.model_fields) - {"status", "version", "route_id"}
        if body.overrides.keys() - allowed:
            raise HTTPException(422, "Неизвестный или неизменяемый параметр сценария")
        try:
            config = ScenarioConfig.model_validate({**scenario.config, **body.overrides})
        except ValidationError as exc:
            raise HTTPException(422, "Некорректные параметры сценария") from exc
        if (
            config.active_vehicles + config.reserve_vehicles > 100
            or config.demand_passengers_per_hour > 20_000
            or config.cycle_minutes > 1440
        ):
            raise HTTPException(422, "Параметры превышают пределы демонстрационного прогона")
        network = read_network(session)
        route = next((route for route in network.routes if route.id == config.route_id), None)
        if route is None or len(route.stop_sequence) < 2:
            raise HTTPException(409, "Для сценария не загружены остановки направления")
        positions = {stop.id: stop.position for stop in network.stops}
        stops = tuple(
            (stop.stop_id, positions[stop.stop_id].longitude, positions[stop.stop_id].latitude)
            for stop in route.stop_sequence
        )
        run = _LiveRun(body, config, stops, route.direction_id, operating_limits(session, route, config))
        with self._lock:
            self._runs[run.record.id] = run
            return run.record.model_copy()

    def _find(self, run_id: str) -> _LiveRun:
        run = self._runs.get(run_id)
        if run is None:
            raise HTTPException(404, "Прогон не найден")
        return run

    def advance(self, run_id: str, seconds: int) -> Snapshot:
        with self._lock:
            run = self._find(run_id)
            if run.record.status == RunStatus.created:
                run.transition(RunStatus.running)
            if run.record.status != RunStatus.running:
                raise HTTPException(409, "Шаг доступен для запущенного прогона")
            try:
                run.simulation.advance(seconds)
            except Exception:
                run.simulation.finish_commands()
                run.transition(RunStatus.failed)
                run.recommendations()
                raise
            run.record.simulation_time = timestamp(run.simulation.second)
            if run.simulation.second == DURATION:
                run.simulation.finish_commands()
                run.transition(RunStatus.completed)
            run.recommendations()
            return run.snapshot()

    def control(self, run_id: str, body: ControlRequest) -> Run:
        transitions = {
            (RunStatus.created, "run"): RunStatus.running,
            (RunStatus.running, "run"): RunStatus.running,
            (RunStatus.running, "pause"): RunStatus.paused,
            (RunStatus.paused, "resume"): RunStatus.running,
        }
        with self._lock:
            run = self._find(run_id)
            status = transitions.get((run.record.status, body.action))
            if status is None:
                raise HTTPException(409, "Действие недоступно в текущем состоянии прогона")
            if body.speed is not None:
                run.record.speed = body.speed
            if status != run.record.status:
                run.transition(status)
            return run.record.model_copy()

    def snapshot(self, run_id: str) -> Snapshot:
        with self._lock:
            return self._find(run_id).snapshot()

    def recommendations(self, run_id: str) -> RecommendationList:
        with self._lock:
            return self._find(run_id).recommendations()

    def decide(self, run_id: str, key: str, body: DecisionCreate) -> Decision:
        with self._lock:
            run = self._find(run_id)
            if not key.strip():
                raise HTTPException(422, "Требуется непустой ключ идемпотентности.")
            replay = run.dispatch.replay(key, body)
            if replay is not None:
                return replay
            run.recommendations()
            return run.dispatch.decide(run.simulation.second, key, body, run.simulation.schedule_command)

    def events(self, run_id: str, after: int, limit: int) -> EventPage:
        with self._lock:
            return self._find(run_id).observations.page(after, limit)
