"""Idempotent S0 seed. All numeric values are explicitly illustrative."""

from sqlalchemy import select

from apps.api.database import SessionLocal
from apps.api.models import ScenarioRecord


def seed() -> None:
    with SessionLocal.begin() as session:
        if session.scalar(select(ScenarioRecord.id).where(ScenarioRecord.id == "akzhar-demo")):
            return
        session.add(
            ScenarioRecord(
                id="akzhar-demo",
                title="Учебный сценарий: Ак-Жар — Ибраимова",
                description="Условные параметры для будущей симуляции; не измерения маршрута № 31.",
                config={"status": "illustrative", "route_id": "route-31-provisional"},
            )
        )


if __name__ == "__main__":
    seed()
