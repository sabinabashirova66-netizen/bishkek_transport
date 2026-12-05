from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from apps.api import main, seed
from apps.api.database import create_database_engine
from apps.api.models import DirectionRecord, RouteRecord, RouteStopRecord, ScenarioRecord, StopRecord
from apps.api.scenario_config import ScenarioConfig
from apps.api.schemas import Network, ScenarioCatalog

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[Config, sessionmaker[Session]]]:
    url = f"sqlite:///{(tmp_path / 'a1.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = create_database_engine(url)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(seed, "SessionLocal", sessions)
    monkeypatch.setattr(main, "SessionLocal", sessions)
    try:
        yield Config(str(ROOT / "db" / "alembic.ini")), sessions
    finally:
        engine.dispose()


def test_clean_migration_seed_and_catalog(database: tuple[Config, sessionmaker[Session]]) -> None:
    alembic, sessions = database
    command.upgrade(alembic, "head")
    command.check(alembic)
    client = TestClient(main.app)
    empty_network = client.get("/api/v1/network")
    assert empty_network.status_code == 200
    assert empty_network.json()["routes"] == []
    assert client.get("/api/v1/scenarios").json() == {"items": []}

    seed.seed()
    seed.seed()
    with sessions() as session:
        for model, expected in [(RouteRecord, 1), (DirectionRecord, 1), (StopRecord, 3),
                                (RouteStopRecord, 3), (ScenarioRecord, 1)]:
            assert session.scalar(select(func.count()).select_from(model)) == expected
        scenario = session.get(ScenarioRecord, seed.SCENARIO_ID)
        assert scenario is not None
        assert ScenarioConfig.model_validate(scenario.config).capacity == 70

    response = client.get("/api/v1/network")
    assert response.status_code == 200
    network = Network.model_validate(response.json())
    assert len(network.routes) == 1
    route = network.routes[0]
    assert route.provenance == "scenario"
    assert all(stop.provenance == "scenario" for stop in network.stops)
    assert [entry.sequence for entry in route.stop_sequence] == [0, 1, 2]
    assert {entry.stop_id for entry in route.stop_sequence} == {stop.id for stop in network.stops}
    assert route.geometry is None
    assert network.approved_turnbacks == []

    response = client.get("/api/v1/scenarios")
    assert response.status_code == 200
    catalog = ScenarioCatalog.model_validate(response.json())
    assert len(catalog.items) == 1
    assert catalog.items[0].illustrative
    assert catalog.items[0].route_id == route.id
    assert "config" not in response.json()["items"][0]

    with pytest.raises(IntegrityError), sessions.begin() as session:
        session.add(RouteStopRecord(direction_id=route.direction_id, sequence=3, stop_id="unknown"))


def test_upgrade_legacy_demo_and_downgrade(database: tuple[Config, sessionmaker[Session]]) -> None:
    alembic, sessions = database
    command.upgrade(alembic, "0001")
    with sessions.begin() as session:
        session.execute(ScenarioRecord.__table__.insert().values(
            id=seed.SCENARIO_ID, title="Сохранённое название", description="S0",
            config={"status": "illustrative", "route_id": "route-31-provisional"},
        ))
    command.upgrade(alembic, "head")
    seed.seed()
    with sessions() as session:
        scenario = session.get(ScenarioRecord, seed.SCENARIO_ID)
        assert scenario is not None
        assert scenario.title == "Сохранённое название"
        assert scenario.route_id == "route-31-provisional"
        assert ScenarioConfig.model_validate(scenario.config).version == "a1-v1"
    command.downgrade(alembic, "0001")
    command.upgrade(alembic, "head")
    seed.seed()
    command.check(alembic)


@pytest.mark.parametrize(
    ("field", "value"),
    [("capacity", 0), ("route_id", "ID с пробелом"), ("cycle_minutes", -1),
     ("demand_passengers_per_hour", "400"), ("reserve_vehicles", -1)],
)
def test_invalid_scenario_inputs(field: str, value: object) -> None:
    valid = ScenarioConfig.model_validate_json(Path(seed.__file__).with_name("scenario.json").read_bytes())
    with pytest.raises(ValidationError):
        ScenarioConfig.model_validate({**valid.model_dump(), field: value})
