"""Run-local dispatcher journal. The run service serializes all calls."""

from collections.abc import Callable
from uuid import uuid4

from fastapi import HTTPException

from apps.api.estimator import timestamp
from apps.api.observations import Observations
from apps.api.recommender import Command, Option
from apps.api.schemas import Decision, DecisionCreate, RecommendationList


class Dispatch:
    def __init__(self, run_id: str, observations: Observations) -> None:
        self._run_id = run_id
        self._observations = observations
        self._current: dict[str, Option] = {}
        self._options: dict[str, Option] = {}
        self._decisions: dict[str, tuple[DecisionCreate, Decision, Decision]] = {}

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
            new.id = str(uuid4())
            self._current[new.kind] = self._options[new.id] = new_option
            self._observations.event(second, "RECOMMENDATION_CREATED", {
                "recommendation_id": new.id, "kind": new.kind, "status": new.status,
            })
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
            id=str(uuid4()), run_id=self._run_id, recommendation_id=item.id, choice=body.choice,
            reason=body.reason, actor=body.actor, decided_at=timestamp(second), execution_status="not_applicable",
        )

        def executed(at: int, applied: bool) -> None:
            decision.execution_status = "applied" if applied else "failed"
            self._observations.event(at, "DECISION_EXECUTION", {
                "decision_id": decision.id, "recommendation_id": item.id,
                "execution_status": decision.execution_status,
                "vehicle_id": option.command.vehicle_id if option.command else None,
                "stop_id": option.command.stop_id if option.command else None,
                "message": "Действие выполнено." if applied else "Действие не выполнено до конца прогона.",
            })

        command = option.command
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
            "kind": item.kind, "vehicle_id": command.vehicle_id if command else None,
            "stop_id": command.stop_id if command else None, "seconds": command.seconds if command else None,
        })
        return response.model_copy()
