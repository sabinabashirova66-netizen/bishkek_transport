"""Persist and resume a three-policy experiment using the normal run service."""

from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from apps.api.estimator import START
from apps.api.models import ExperimentGroupRecord
from apps.api.runs import RunService, require_run
from apps.api.schemas import (
    ComparisonCreate, ExperimentCreate, ExperimentGroup, ExperimentRun, Policy, RunCreate, RunStatus,
)
from apps.api.seed import insert_once
from apps.api.simulation import DURATION

STEP_SECONDS = 60


def get_group(session: Session, group_id: str) -> ExperimentGroupRecord:
    group = session.get(ExperimentGroupRecord, group_id)
    if group is None:
        raise HTTPException(404, "Группа эксперимента не найдена")
    return group


def describe(session: Session, group_id: str) -> ExperimentGroup:
    group = get_group(session, group_id)
    records = [require_run(session, item) for item in group.run_ids]
    if group.comparison:
        status = "completed"
    elif any(run.status == "failed" for run in records):
        status = "failed"
    elif all(run.status == "created" for run in records):
        status = "created"
    else:
        status = "running"
    return ExperimentGroup.model_validate({
        "id": group.id, "inputs": group.inputs, "manifest_hash": records[0].manifest_hash,
        "status": status, "comparison": group.comparison,
        "runs": [ExperimentRun(
            run_id=run.id, policy=Policy(run.policy), status=RunStatus(run.status),
            simulation_seconds=int(((run.simulation_time or START) - START).total_seconds()),
            duration_seconds=DURATION,
        ) for run in records],
    })


def create_group(session: Session, service: RunService, key: str, body: ExperimentCreate) -> ExperimentGroup:
    if not key.strip() or len(key) > 200:
        raise HTTPException(422, "Недопустимый ключ идемпотентности")
    group_id = str(uuid5(NAMESPACE_URL, f"akzhar:experiment:{key}"))
    inputs = body.model_dump()
    insert_once(session, ExperimentGroupRecord, id=group_id, request_key=key, inputs=inputs, run_ids=[])
    group = get_group(session, group_id)
    if group.inputs != inputs:
        raise HTTPException(409, "Ключ уже использован для другого эксперимента")
    if not group.run_ids:
        runs = [service.create(RunCreate(**inputs, policy=policy), session, automatic=True,
                               experiment_group_id=group_id) for policy in Policy]
        if len({run.manifest_hash for run in runs}) != 1:
            raise HTTPException(409, "Входы эксперимента изменились при создании прогонов")
        group.run_ids = [run.id for run in runs]
    session.commit()
    return describe(session, group_id)


def execute_group(sessions: sessionmaker[Session], service: RunService, group_id: str) -> None:
    with sessions() as session:
        group = get_group(session, group_id)
        if group.comparison:
            return
        ids = group.run_ids
        session.commit()
        # Each step commits its observations, decision, and replay operation together.
        for run_id in ids:
            while True:
                record = require_run(session, run_id)
                status = record.status
                session.commit()
                if status == "failed":
                    return
                if status == "completed":
                    break
                service.advance(run_id, STEP_SECONDS, session, automatic=True)
        statement = update(ExperimentGroupRecord).where(ExperimentGroupRecord.id == group_id)
        session.execute(statement.values(request_key=ExperimentGroupRecord.request_key))
        group = get_group(session, group_id)
        if group.comparison is None:
            result = service.comparison(ComparisonCreate(run_ids=ids), session, commit=False)
            group.comparison = result.model_dump(mode="json")
        session.commit()
