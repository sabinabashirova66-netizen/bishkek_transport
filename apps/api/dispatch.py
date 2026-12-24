"""Run-local dispatcher journal. The run service serializes all calls."""

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy.orm import Session

from apps.api.estimator import timestamp
from apps.api.models import DecisionRecord, RecommendationRecord
from apps.api.observations import Observations
from apps.api.recommender import Command, Option
from apps.api.schemas import (
    Decision, DecisionCreate, DriverCommand, DriverHold, RecommendationList, RunEvent, VehicleState,
)


DRIVER_COMMAND_KINDS: dict[str, Literal["HOLD", "TRANSFER", "RETURN_TRANSFER"]] = {
    "HOLD": "HOLD", "TRANSFER": "TRANSFER", "RETURN_TRANSFER": "RETURN_TRANSFER",
}


class Dispatch:
    def __init__(self, run_id: str, observations: Observations) -> None:
        self._run_id = run_id
        self._observations = observations
        self._current: dict[str, Option] = {}
        self._options: dict[str, Option] = {}
        self._decisions: dict[str, tuple[DecisionCreate, Decision, Decision]] = {}
        self._acknowledged: dict[str, datetime] = {}

    def register(self, second: int, option: Option) -> None:
        item = option.recommendation
        self._options[item.id] = option
        self._observations.event(second, "RECOMMENDATION_CREATED", {
            "recommendation_id": item.id, "kind": item.kind, "status": item.status,
        })

    def driver_commands(self) -> list[DriverCommand]:
        commands = []
        for body, _, decision in reversed(self._decisions.values()):
            status = decision.execution_status
            command = self._options[body.recommendation_id].command
            if (body.actor.startswith("policy:") or status == "not_applicable" or command is None
                    or command.stop_id is None or command.trip_id is None):
                continue
            kind = DRIVER_COMMAND_KINDS.get(command.kind)
            if kind is None:
                continue
            commands.append(DriverCommand(
                id=decision.id, kind=kind, stop_id=command.stop_id, trip_id=command.trip_id,
                vehicle_id=command.vehicle_id, seconds=command.seconds, execution_status=status,
                source_route_id=command.source_route_id, destination_route_id=command.destination_route_id,
                acknowledged_at=self._acknowledged.get(decision.id),
            ))
        return commands

    def origin_route(self, vehicle_id: str, current_route: str) -> str | None:
        for body, _, decision in reversed(self._decisions.values()):
            if decision.execution_status != "applied":
                continue
            command = self._options[body.recommendation_id].command
            if (command and command.kind == "TRANSFER" and command.vehicle_id == vehicle_id
                    and command.destination_route_id == current_route):
                return command.source_route_id
        return None

    def acknowledge(self, second: int, decision_id: str, vehicle_id: str) -> tuple[DriverCommand, bool]:
        command = next((item for item in self.driver_commands()
                        if item.id == decision_id and item.vehicle_id == vehicle_id), None)
        if command is None:
            raise HTTPException(404, "Команда для этого автобуса не найдена.")
        if command.acknowledged_at is not None:
            return command, False
        command.acknowledged_at = self._acknowledged[decision_id] = timestamp(second)
        self._observations.event(second, "DRIVER_COMMAND_ACKNOWLEDGED", {
            "decision_id": decision_id, "vehicle_id": vehicle_id,
        })
        return command, True

    def refresh(self, second: int, options: list[Option]) -> RecommendationList:
        now = timestamp(second)
        incoming = {option.recommendation.kind: option for option in options}
        for kind, previous in list(self._current.items()):
            old = previous.recommendation
            new_option = incoming.get(old.kind)
            if new_option is not None and old.expires_at > now:
                comparable = {"id", "status", "expires_at"}
                if (old.model_dump(exclude=comparable) == new_option.recommendation.model_dump(exclude=comparable)
                        and previous.command == new_option.command):
                    incoming.pop(old.kind)
                    continue
            if old.status != "decided":
                old.status = "expired"
                self._observations.event(second, "RECOMMENDATION_EXPIRED", {"recommendation_id": old.id})
            del self._current[kind]
        for new_option in incoming.values():
            new = new_option.recommendation
            new.id = str(uuid5(UUID(self._run_id), f"recommendation:{self._observations.sequence + 1}"))
            self._current[new.kind] = new_option
            self.register(second, new_option)
        items = {option.recommendation.id: option.recommendation for option in self._current.values()}
        items.update((key, option.recommendation) for key, option in self._options.items()
                     if option.recommendation.status == "decided")
        return RecommendationList(items=[item.model_copy(deep=True) for item in items.values()])

    def replay(self, key: str, body: DecisionCreate) -> Decision | None:
        previous = self._decisions.get(key)
        if previous is None:
            return None
        previous_body, response, _ = previous
        if body != previous_body:
            raise HTTPException(409, "Ключ идемпотентности уже использован для другого решения.")
        return response.model_copy()

    def decide(
        self, second: int, key: str, body: DecisionCreate,
        schedule: Callable[[Command, Callable[[int, bool], None]], bool],
    ) -> Decision:
        option = self._options.get(body.recommendation_id)
        if option is None:
            raise HTTPException(404, "Рекомендация не найдена.")
        item = option.recommendation
        if item.status != "available":
            raise HTTPException(409, item.unavailable_reason or "Рекомендация уже закрыта или устарела.")
        decision = Decision(
            id=str(uuid5(UUID(self._run_id), f"decision:{key}")), run_id=self._run_id, recommendation_id=item.id, choice=body.choice,
            reason=body.reason, actor=body.actor, decided_at=timestamp(second), execution_status="not_applicable",
        )

        command = option.command

        def executed(at: int, applied: bool) -> None:
            decision.execution_status = "applied" if applied else "failed"
            self._observations.event(at, "DECISION_EXECUTION", {
                "decision_id": decision.id, "recommendation_id": item.id,
                "execution_status": decision.execution_status,
                "vehicle_id": command.vehicle_id if command else None,
                "stop_id": command.stop_id if command else None,
                "source_route_id": command.source_route_id if command else None,
                "destination_route_id": command.destination_route_id if command else None,
                "message": "Действие выполнено." if applied else "Действие не выполнено до конца прогона.",
            })

        if body.choice == "accept" and command is not None:
            if not schedule(command, executed):
                raise HTTPException(409, "Рейс или резервная машина больше недоступны.")
            decision.execution_status = "pending"
        item.status = "decided"
        response = decision.model_copy()
        self._decisions[key] = (body.model_copy(), response, decision)
        self._observations.event(second, "DECISION_RECORDED", {
            "decision_id": decision.id, "recommendation_id": item.id, "choice": decision.choice,
            "execution_status": decision.execution_status, "actor": decision.actor, "reason": decision.reason,
            "source_route_id": command.source_route_id if command else None,
            "destination_route_id": command.destination_route_id if command else None,
            "kind": item.kind, "vehicle_id": command.vehicle_id if command else None,
            "stop_id": command.stop_id if command else None, "seconds": command.seconds if command else None,
        })
        return response.model_copy()

    def driver_holds(self, vehicles: list[VehicleState]) -> list[DriverHold]:
        active = {vehicle.vehicle_id: vehicle for vehicle in vehicles}
        holds = []
        for body, _, decision in self._decisions.values():
            if body.actor.startswith("policy:") or decision.execution_status not in {"pending", "applied"}:
                continue
            command = self._options[body.recommendation_id].command
            if command is None or command.kind != "HOLD" or command.stop_id is None:
                continue
            vehicle = active.get(command.vehicle_id)
            if vehicle is None or vehicle.trip_id != command.trip_id:
                continue
            relevant_stop = vehicle.next_stop_id if decision.execution_status == "pending" else vehicle.stopped_at_id
            if relevant_stop == command.stop_id:
                holds.append(DriverHold(
                    id=decision.id, vehicle_id=command.vehicle_id, stop_id=command.stop_id, seconds=command.seconds,
                ))
        return holds

    def rejection_count(self) -> int:
        return sum(body.choice == "reject" for body, _, _ in self._decisions.values())

    def persist(self, session: Session, events: list[RunEvent]) -> None:
        recommendation_ids = {event.payload["recommendation_id"] for event in events
                              if event.kind.startswith("RECOMMENDATION_") or event.kind == "DECISION_RECORDED"}
        for recommendation_id in recommendation_ids:
            item = self._options[str(recommendation_id)].recommendation
            session.merge(RecommendationRecord(**item.model_dump(mode="json",
                          exclude={"expires_at"}), expires_at=item.expires_at))
        if recommendation_ids:
            session.flush()
        decision_ids = {event.payload["decision_id"] for event in events
                        if event.kind in {"DECISION_RECORDED", "DECISION_EXECUTION"}}
        for key, (_, _, decision) in self._decisions.items():
            if decision.id in decision_ids:
                command = self._options[decision.recommendation_id].command
                session.merge(DecisionRecord(
                    idempotency_key=key, command=asdict(command) if command else None, **decision.model_dump(),
                ))
