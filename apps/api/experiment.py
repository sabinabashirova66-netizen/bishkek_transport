"""Reproducible A6 experiment using the same persisted commands as the HTTP API."""

from argparse import ArgumentParser
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from apps.api.database import SessionLocal
from apps.api.estimator import START
from apps.api.models import ScenarioRecord
from apps.api.runs import RunService, _LiveRun, require_run
from apps.api.schemas import ComparisonCreate, DecisionCreate, Policy, Recommendation, RunCreate
from apps.api.seed import SCENARIO_ID, seed
from apps.api.simulation import DURATION

STEP_SECONDS = 30
DEFAULT_SEED = 42
EXPERIMENT_VERSION = "a6-v1"


@dataclass(frozen=True)
class Preset:
    id: str
    title: str
    demand_levels: tuple[int, int]
    delay_levels: tuple[int, int]


PRESETS = (
    Preset("a6-headway", "Сбой интервалов при достаточной вместимости", (80, 110), (105, 135)),
    Preset("a6-overload", "Утреннее переполнение при стабильных интервалах", (950, 1150), (0, 30)),
)
BASE_PARAMETERS = {
    "capacity": 35,
    "cycle_minutes": 24,
    "active_vehicles": 6,
    "reserve_vehicles": 1,
    "planning_load_ratio": 0.85,
    "traffic_jitter_seconds": 0,
}


def install_presets(session: Session) -> None:
    demo = session.get(ScenarioRecord, SCENARIO_ID)
    if demo is None:
        raise ValueError("Seed the demo network before installing A6 presets")
    for preset in PRESETS:
        session.merge(ScenarioRecord(
            id=preset.id, title=preset.title, description="Условный сценарий A6.",
            route_id=demo.route_id,
            config={
                **demo.config, **BASE_PARAMETERS, "version": EXPERIMENT_VERSION,
                "demand_passengers_per_hour": preset.demand_levels[0],
                "alternating_delay_seconds": preset.delay_levels[0],
            },
        ))
    session.commit()


def select_action(policy: Policy, items: list[Recommendation]) -> Recommendation | None:
    kind = {
        Policy.HEADWAY: "HOLD",
        Policy.CAPACITY_AWARE: "DISPATCH_RESERVE",
    }.get(policy)
    return next((item for item in items if item.kind == kind and item.status == "available"), None)


def run_policy(
    service: RunService, session: Session, preset: Preset, policy: Policy, seed_value: int,
    demand: int, delay: int,
) -> dict[str, Any]:
    request = RunCreate(
        scenario_id=preset.id, policy=policy, seed=seed_value,
        overrides={"demand_passengers_per_hour": demand, "alternating_delay_seconds": delay},
    )
    run = service.create(request, session)
    estimates: list[tuple[str, int, int, float | None]] = []
    alerts: set[tuple[str, str]] = set()
    for second in range(STEP_SECONDS, DURATION + 1, STEP_SECONDS):
        snapshot = service.advance(run.id, STEP_SECONDS, session)
        latest = {item.stop_id: item for item in snapshot.measurements}
        alerts.update(
            (stop_id, item.trip_id) for stop_id, item in latest.items()
            if any(alert.id == f"a3-capacity-{stop_id}-{item.trip_id}" for alert in snapshot.alerts)
        )
        if second % 900 == 900 - STEP_SECONDS:
            estimates.extend((
                item.stop_id, int((item.window_start - START).total_seconds()),
                second, item.passengers_per_hour.value,
            ) for item in snapshot.estimates)

        if second < DURATION and policy != Policy.FIXED:
            action = select_action(policy, service.recommendations(run.id, session).items)
            if action is not None:
                service.decide(run.id, f"{policy.value}:{second}", DecisionCreate(
                    recommendation_id=action.id, choice="accept", actor=EXPERIMENT_VERSION,
                    reason=f"Experiment policy {policy.value}",
                ), session)

    # Read the committed result and replay the persisted history before consulting truth.
    metrics = service.metrics(run.id, session)
    record = require_run(session, run.id)
    restored = _LiveRun.restore(record)
    replay_metrics = restored.simulation.metrics(run.id, metrics.completed_at, restored.dispatch.rejection_count())
    if replay_metrics != metrics or restored.record.manifest_hash != run.manifest_hash:
        raise RuntimeError("Persisted run and replay disagree")
    events = restored.observations.since(0)
    decisions = {event.payload["decision_id"]: event for event in events if event.kind == "DECISION_RECORDED"}
    commands = [
        {
            "at": decisions[event.payload["decision_id"]].occurred_at.isoformat(),
            "kind": decisions[event.payload["decision_id"]].payload["kind"],
            "vehicle_id": event.payload["vehicle_id"],
            "stop_id": event.payload["stop_id"],
            "hold_seconds": decisions[event.payload["decision_id"]].payload["seconds"],
            "result": event.payload["execution_status"],
            "execution_at": event.occurred_at.isoformat(),
        }
        for event in events if event.kind == "DECISION_EXECUTION"
    ]
    return {
        "run_id": run.id,
        "policy": policy.value,
        "manifest_hash": run.manifest_hash,
        "commands": commands,
        "metrics": metrics.model_dump(mode="json", exclude={"completed_at", "run_id"}),
        "research": restored.simulation.research_metrics(estimates, alerts),
    }


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    seed()
    service = RunService()
    cells = []
    with SessionLocal() as session:
        install_presets(session)
        for preset in PRESETS:
            for demand in preset.demand_levels:
                for delay in preset.delay_levels:
                    runs = [run_policy(service, session, preset, policy, args.seed, demand, delay) for policy in Policy]
                    comparison = service.comparison(ComparisonCreate(run_ids=[run["run_id"] for run in runs]), session)
                    cells.append({
                        "scenario": preset.id, "demand_passengers_per_hour": demand,
                        "alternating_delay_seconds": delay, "comparison_id": comparison.id, "runs": runs,
                    })
    args.output.write_text(json.dumps({
        "seed": args.seed, "version": EXPERIMENT_VERSION, "base_parameters": BASE_PARAMETERS,
        "step_seconds": STEP_SECONDS, "duration_seconds": DURATION, "cells": cells,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
