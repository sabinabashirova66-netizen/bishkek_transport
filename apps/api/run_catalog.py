"""Read persisted run metadata without loading the simulator."""

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, load_only

from apps.api.models import RunRecord
from apps.api.schemas import CatalogRun, RunPage


def page(session: Session, *, scenario_id: str | None, status: str | None,
         run_mode: str | None, after: str | None, limit: int) -> RunPage:
    query = select(RunRecord).options(load_only(
        RunRecord.id, RunRecord.scenario_id, RunRecord.policy, RunRecord.seed, RunRecord.status,
        RunRecord.run_mode, RunRecord.created_at, RunRecord.manifest_hash, RunRecord.experiment_group_id,
    ))
    for column, value in ((RunRecord.scenario_id, scenario_id), (RunRecord.status, status),
                          (RunRecord.run_mode, run_mode)):
        if value is not None:
            query = query.where(column == value)
    if after is not None:
        created_at = session.scalar(select(RunRecord.created_at).where(RunRecord.id == after))
        if created_at is None:
            raise HTTPException(422, "Неизвестный курсор каталога")
        query = query.where(or_(
            RunRecord.created_at < created_at,
            and_(RunRecord.created_at == created_at, RunRecord.id < after),
        ))
    records = session.scalars(query.order_by(RunRecord.created_at.desc(), RunRecord.id.desc()).limit(limit + 1)).all()
    return RunPage(items=[CatalogRun.model_validate(record) for record in records[:limit]],
                   next_after=records[limit - 1].id if len(records) > limit else None)
