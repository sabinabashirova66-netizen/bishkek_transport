"""Install the provisional catalog and upgrade the S0 demo in one transaction."""

from pathlib import Path
from typing import Any, cast

from pydantic import TypeAdapter
from sqlalchemy import Table, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from apps.api.catalog import NETWORK_ID
from apps.api.database import Base, SessionLocal
from apps.api.models import (
    DirectionRecord, NetworkRecord, RouteRecord, RouteStopRecord, ScenarioRecord, StopRecord,
)
from apps.api.scenario_config import DomainId, ScenarioConfig
from apps.api.schemas import Position, Stop

SCENARIO_ID = "akzhar-demo"
DIRECTION_ID = "akzhar-ibraimova-provisional"
TITLE = "Учебный сценарий: Ак-Жар — Ибраимова"
DESCRIPTION = "Условный сценарий для симуляции. Геометрия и измерения маршрута № 31 не подтверждены."
STOPS = (
    ("stop-akzhar-provisional", "Ак-Жар", 74.6530, 42.9240),
    ("stop-intermediate-provisional", "Промежуточная остановка", 74.6350, 42.9090),
    ("stop-ibraimova-provisional", "Ибраимова", 74.6170, 42.8880),
)


def insert_once(session: Session, model: type[Base], **values: Any) -> None:
    table = cast(Table, model.__table__)
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        session.execute(postgres_insert(table).values(**values).on_conflict_do_nothing(
            index_elements=list(table.primary_key.columns)
        ))
    elif dialect == "sqlite":
        session.execute(sqlite_insert(table).values(**values).on_conflict_do_nothing(
            index_elements=list(table.primary_key.columns)
        ))
    else:
        raise ValueError(f"Неподдерживаемая СУБД для seed: {dialect}")


def seed() -> None:
    config = ScenarioConfig.model_validate_json(Path(__file__).with_name("scenario.json").read_bytes())
    ids: TypeAdapter[str] = TypeAdapter(DomainId)
    for value in (NETWORK_ID, SCENARIO_ID, DIRECTION_ID, *(stop[0] for stop in STOPS)):
        ids.validate_python(value)
    stops = [
        Stop(id=stop_id, name=name, position=Position(longitude=lon, latitude=lat), provenance="scenario")
        for stop_id, name, lon, lat in STOPS
    ]
    if len({stop.id for stop in stops}) != len(stops):
        raise ValueError("Идентификаторы остановок должны быть уникальными")

    with SessionLocal.begin() as session:
        insert_once(
            session, NetworkRecord, id=NETWORK_ID,
            attribution="Сценарные точки для учебного прототипа. Проверенный GeoJSON ожидается.",
        )
        insert_once(
            session, RouteRecord, id=config.route_id, network_id=NETWORK_ID,
            name="Ак-Жар — Ибраимова", provenance="scenario",
        )
        insert_once(session, DirectionRecord, id=DIRECTION_ID, route_id=config.route_id)
        for sequence, stop in enumerate(stops):
            insert_once(
                session, StopRecord, id=stop.id, network_id=NETWORK_ID,
                name=stop.name, longitude=stop.position.longitude, latitude=stop.position.latitude,
                provenance=stop.provenance,
            )
            insert_once(
                session, RouteStopRecord, direction_id=DIRECTION_ID,
                sequence=sequence, stop_id=stop.id,
            )

        values = {"route_id": config.route_id, "config": config.model_dump(), "description": DESCRIPTION}
        insert_once(session, ScenarioRecord, id=SCENARIO_ID, title=TITLE, **values)
        session.execute(
            update(ScenarioRecord)
            .where(ScenarioRecord.id == SCENARIO_ID, ScenarioRecord.route_id.is_(None))
            .values(**values)
        )


if __name__ == "__main__":
    seed()
