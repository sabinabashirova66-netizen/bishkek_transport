import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.models import ScenarioRecord
from apps.api.schemas import Recommendation, Snapshot
from apps.api import seed as seed_module

ROOT = Path(__file__).resolve().parents[2]


def test_health_and_pending_contract() -> None:
    client = TestClient(app)
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    pending = client.get("/api/v1/network")
    assert pending.status_code == 501
    assert pending.json()["code"] == "501"


def test_examples_and_no_hidden_queue() -> None:
    for name in ("normal-trip", "overload"):
        payload = json.loads((ROOT / "contracts" / "examples" / f"{name}.json").read_text(encoding="utf-8"))
        Snapshot.model_validate(payload)
        assert "queue" not in json.dumps(payload).lower()
        assert "passenger_list" not in json.dumps(payload).lower()
    recommendation = json.loads((ROOT / "contracts" / "examples" / "no-reserve.json").read_text(encoding="utf-8"))
    Recommendation.model_validate(recommendation)
    assert recommendation["status"] == "unavailable"


def test_migration_and_seed_are_repeatable(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    db_file = ROOT / "s0-test.db"
    if db_file.exists():
        db_file.unlink()
    database_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    engine = create_engine(database_url)
    monkeypatch.setattr(seed_module, "SessionLocal", sessionmaker(bind=engine))
    try:
        command.upgrade(Config(str(ROOT / "db" / "alembic.ini")), "head")
        seed_module.seed()
        seed_module.seed()
        with Session(engine) as session:
            records = session.scalars(select(ScenarioRecord)).all()
        assert len(records) == 1
        assert records[0].config["status"] == "illustrative"
    finally:
        engine.dispose()
        db_file.unlink(missing_ok=True)
