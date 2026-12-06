from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from apps.api import main, runs, seed
from apps.api.database import create_database_engine
from apps.api.estimator import Estimator, GpsReading, StopReading
from apps.api.runs import RunService
from apps.api.schemas import EventPage, Policy, Run, Snapshot

RUNS = "/api/v1/runs"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    url = f"sqlite:///{(tmp_path / 'a2.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = create_database_engine(url)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(main, "SessionLocal", sessions)
    monkeypatch.setattr(seed, "SessionLocal", sessions)
    monkeypatch.setattr(main, "run_service", RunService())
    try:
        command.upgrade(Config("db/alembic.ini"), "head")
        seed.seed()
        with TestClient(main.app) as test_client:
            yield test_client
    finally:
        engine.dispose()


def create(client: TestClient, policy: Policy) -> Run:
    response = client.post(RUNS, json={
        "scenario_id": seed.SCENARIO_ID, "policy": policy.value, "seed": 23,
        "overrides": {"capacity": 5},
    })
    assert response.status_code == 201, response.text
    return Run.model_validate(response.json())


def test_run_lifecycle_and_public_json(client: TestClient) -> None:
    assert client.get(f"{RUNS}/unknown/snapshot").status_code == 404
    assert client.post(RUNS, json={
        "scenario_id": seed.SCENARIO_ID, "policy": "FIXED", "seed": 23,
        "overrides": {"route_id": "other"},
    }).status_code == 422
    run = create(client, Policy.FIXED)
    path = f"{RUNS}/{run.id}"
    initial = Snapshot.model_validate(client.get(f"{path}/snapshot").json())
    assert initial.status == "created"
    assert initial.vehicles[0].load.value is None

    stepped = client.post(f"{path}/advance", json={"simulation_seconds": 60})
    assert stepped.status_code == 200, stepped.text
    snapshot = Snapshot.model_validate(stepped.json())
    assert snapshot.status == "running"
    assert snapshot.vehicles[0].position is not None
    network = client.get("/api/v1/network").json()
    origin = next(stop for stop in network["stops"] if stop["id"] == "stop-akzhar-provisional")
    assert snapshot.vehicles[0].position.model_dump() != origin["position"]
    assert snapshot.vehicles[0].next_stop_id == "stop-intermediate-provisional"

    paused = client.post(f"{path}/control", json={"action": "pause", "speed": 2})
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    assert paused.json()["speed"] == 2
    assert client.post(f"{path}/advance", json={"simulation_seconds": 60}).status_code == 409
    assert client.get(f"{path}/snapshot").json()["simulation_time"] == stepped.json()["simulation_time"]
    assert client.post(f"{path}/control", json={"action": "resume"}).json()["status"] == "running"

    for _ in range(2):
        completed = client.post(f"{path}/advance", json={"simulation_seconds": 3600})
        assert completed.status_code == 200
    snapshot = Snapshot.model_validate(completed.json())
    assert snapshot.status == "completed"
    assert (snapshot.simulation_time - initial.simulation_time).total_seconds() == 7200
    assert client.post(f"{path}/control", json={"action": "resume"}).status_code == 409
    assert client.post(f"{path}/advance", json={"simulation_seconds": 1}).status_code == 409

    after = 0
    sequences = []
    while True:
        response = client.get(f"{path}/events", params={"after": after, "limit": 7})
        assert response.status_code == 200
        page = EventPage.model_validate(response.json())
        sequences.extend(item.sequence for item in page.items)
        for item in page.items:
            expected = {
                "RUN_STATUS": {"status"},
                "RECOMMENDATION_CREATED": {"recommendation_id", "kind", "status"},
                "RECOMMENDATION_EXPIRED": {"recommendation_id"},
                "GPS": {"vehicle_id", "trip_id", "longitude", "latitude", "source"},
                "BOARD": {"vehicle_id", "trip_id", "stop_id", "count", "source"},
                "ALIGHT": {"vehicle_id", "trip_id", "stop_id", "count", "source"},
            }
            assert set(item.payload) == expected[item.kind]
        for payload in (completed.text, response.text):
            for field in ('"queue"', '"q"', '"passenger_list"', '"onboard"', '"destination"', '"passengers":'):
                assert field not in payload.lower()
        if page.next_after is None:
            break
        assert page.next_after == page.items[-1].sequence
        after = page.next_after
    assert sequences == list(range(1, snapshot.sequence + 1))


def test_same_manifest_for_all_policy_labels(client: TestClient) -> None:
    hashes = {create(client, policy).manifest_hash for policy in Policy}
    assert None not in hashes
    assert len(hashes) == 1


def test_snapshot_estimator_receives_only_observations(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    visits: list[StopReading] = []

    class CheckedEstimator(Estimator):
        def __init__(self, direction_id: str, stop_ids: tuple[str, ...]) -> None:
            assert type(direction_id) is str and direction_id
            assert type(stop_ids) is tuple and all(type(stop_id) is str for stop_id in stop_ids)
            super().__init__(direction_id, stop_ids)

        def stop(self, reading: StopReading, gps: GpsReading | None = None):
            assert type(reading) is StopReading
            assert type(gps) is GpsReading
            assert all(type(value) in (int, str, bool) for value in vars(reading).values())
            assert all(type(value) in (int, float, str, type(None)) for value in vars(gps).values())
            visits.append(reading)
            return super().stop(reading, gps)

        def vehicle(self, gps: GpsReading, capacity: int, second: int):
            assert type(gps) is GpsReading
            assert all(type(value) in (int, float, str, type(None)) for value in vars(gps).values())
            assert type(capacity) is type(second) is int
            return super().vehicle(gps, capacity, second)

    monkeypatch.setattr(runs, "Estimator", CheckedEstimator)
    run = create(client, Policy.FIXED)
    path = f"{RUNS}/{run.id}"
    initial = Snapshot.model_validate(client.get(f"{path}/snapshot").json())
    assert initial.data_quality == "insufficient_data"
    assert initial.estimates and all(
        estimate.passengers_per_hour.value is None for estimate in initial.estimates
    )

    response = client.post(f"{path}/advance", json={"simulation_seconds": 1800})
    assert response.status_code == 200, response.text
    snapshot = Snapshot.model_validate(response.json())
    assert snapshot == Snapshot.model_validate(client.get(f"{path}/snapshot").json())
    assert len(visits) == len(snapshot.measurements) > 0
    assert any(measurement.boardings.censored for measurement in snapshot.measurements)
    assert any(alert.kind == "CAPACITY_RISK" for alert in snapshot.alerts)

def test_dispatch_decisions_are_idempotent_and_reserve_is_claimed_once(client: TestClient) -> None:
    path = f"{RUNS}/{create(client, Policy.FIXED).id}"
    first = client.get(f"{path}/recommendations").json()["items"]
    no_action = next(item for item in first if item["kind"] == "NO_ACTION")
    reject = {"recommendation_id": no_action["id"], "choice": "reject", "actor": "Диспетчер"}
    headers = {"Idempotency-Key": "reject"}
    rejected = client.post(f"{path}/decisions", json=reject, headers=headers)
    assert rejected.status_code == 201
    assert rejected.json()["execution_status"] == "not_applicable"
    assert client.post(f"{path}/decisions", json=reject, headers=headers).json() == rejected.json()
    assert client.post(f"{path}/decisions", json={**reject, "choice": "accept"}, headers=headers).status_code == 409

    before = client.post(f"{path}/advance", json={"simulation_seconds": 1450}).json()
    options = client.get(f"{path}/recommendations").json()["items"]
    release = next(item for item in options if item["kind"] == "DISPATCH_RESERVE")
    assert release["status"] == "available"
    accept = {"recommendation_id": release["id"], "choice": "accept", "actor": "Диспетчер"}

    def submit(key: str):
        return client.post(f"{path}/decisions", json=accept, headers={"Idempotency-Key": key})

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(submit, ("release-a", "release-b")))
    assert sorted(response.status_code for response in responses) == [201, 409]
    winner = next(key for key, response in zip(("release-a", "release-b"), responses) if response.status_code == 201)
    accepted = submit(winner).json()
    assert accepted["execution_status"] == "pending"
    same_time = client.get(f"{path}/snapshot").json()
    assert same_time["measurements"] == before["measurements"]
    assert same_time["vehicles"] == before["vehicles"]
    remaining = client.get(f"{path}/recommendations").json()["items"]
    assert any(item["kind"] == "DISPATCH_RESERVE" and item["status"] == "unavailable" for item in remaining)

    next_step = client.post(f"{path}/advance", json={"simulation_seconds": 1}).json()
    assert next_step["measurements"][:len(before["measurements"])] == before["measurements"]
    assert submit(winner).json() == accepted
    events = client.get(f"{path}/events", params={"limit": 500}).json()["items"]
    executions = [item for item in events if item["kind"] == "DECISION_EXECUTION"]
    assert len(executions) == 1
    assert executions[0]["payload"]["execution_status"] == "applied"
    assert executions[0]["occurred_at"] == next_step["simulation_time"]
