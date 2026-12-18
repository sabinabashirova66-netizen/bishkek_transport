import asyncio
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.types import Message
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker
import yaml

from apps.api import integration_seed, main, runs, seed
from apps.api.database import create_database_engine
from apps.api.estimator import Estimator, GpsReading, StopReading
from apps.api.models import ComparisonRunRecord, DecisionRecord, RunMetricsRecord, ScenarioRecord
from apps.api.network_import import Corridor, import_corridor
from apps.api.runs import RunService
from apps.api.schemas import Comparison, EventPage, ExperimentCreate, Policy, Run, RunEvent, RunMetrics, Snapshot
from apps.api.experiment_groups import create_group
from contracts.a8.draft import MeasurementDTO, RunDTO

RUNS = "/api/v1/runs"
GROUPS = "/api/v1/experiment-groups"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    url = os.getenv("AKZHAR_TEST_DATABASE_URL") or f"sqlite:///{(tmp_path / 'a2.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    engine = create_database_engine(url)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(main, "SessionLocal", sessions)
    monkeypatch.setattr(seed, "SessionLocal", sessions)
    monkeypatch.setattr(main, "run_service", RunService())
    try:
        command.upgrade(Config("db/alembic.ini"), "head")
        seed.seed()
        monkeypatch.setenv("AKZHAR_DISPATCHER_PASSWORD", "pytest-dispatch")
        with TestClient(main.app) as test_client:
            assert test_client.post("/api/v1/session", json={
                "username": "dispatcher", "password": "pytest-dispatch",
            }).status_code == 200
            yield test_client
    finally:
        engine.dispose()


def create(client: TestClient, policy: Policy, scenario_id: str = seed.SCENARIO_ID) -> Run:
    response = client.post(RUNS, json={
        "scenario_id": scenario_id, "policy": policy.value, "seed": 23,
        "overrides": {"capacity": 5},
    })
    assert response.status_code == 201, response.text
    return Run.model_validate(response.json())


@pytest.mark.parametrize("scenario,policy,kind", [
    ("a7-headway", "HEADWAY", "HOLD"), ("a7-overload", "CAPACITY_AWARE", "DISPATCH_RESERVE"),
])
def test_experiment_triplet_and_resume(client, monkeypatch, scenario, policy, kind):
    monkeypatch.setattr(integration_seed, "SessionLocal", main.SessionLocal)
    integration_seed.main()
    payload = {"scenario_id": scenario, "seed": 42}
    with main.SessionLocal() as session:
        initial = create_group(session, main.run_service, "trial", ExperimentCreate(**payload))
        run_id = initial.runs[0].run_id
        main.run_service.advance(run_id, 60, session, automatic=True)
    monkeypatch.setattr(main, "run_service", RunService())
    path = f"{GROUPS}/{initial.id}"
    before = client.get(path).json()
    assert client.get(path + "/export").status_code == 409
    assert before["runs"][0]["simulation_seconds"] == 60
    assert client.get(path).json() == before
    assert client.post(f"{RUNS}/{run_id}/advance", json={"simulation_seconds": 60}).status_code == 409
    assert client.post(path + "/resume").status_code == 202
    result = client.get(path).json()
    assert result["status"] == "completed"
    assert result["comparison"]["run_mode"] == "automatic"
    export = client.get(path + "/export")
    assert export.json() == result["comparison"]
    assert export.headers["content-disposition"] == f'attachment; filename="comparison-{export.json()["id"]}.json"'
    filters = {"scenario_id": scenario, "status": "completed", "run_mode": "automatic", "limit": 2}
    page1 = client.get(RUNS, params=filters).json()
    page2 = client.get(RUNS, params={**filters, "after": page1["next_after"]}).json()
    assert len(page1["items"]) == 2 and len(page2["items"]) == 1 and page2["next_after"] is None
    assert {row["id"] for row in page1["items"] + page2["items"]} == {row["run_id"] for row in result["runs"]}
    assert all(row["experiment_group_id"] == initial.id for row in page1["items"] + page2["items"])
    assert client.get(RUNS, params={**filters, "after": "missing"}).status_code == 422
    assert client.post(GROUPS, json=payload, headers={"Idempotency-Key": "trial"}).json() == result
    assert client.post(GROUPS, json={**payload, "seed": 43}, headers={"Idempotency-Key": "trial"}).status_code == 409
    for item in result["runs"]:
        events = []
        cursor = 0
        while cursor is not None:
            page = client.get(f"{RUNS}/{item['run_id']}/events?limit=500&after={cursor}").json()
            events.extend(page["items"])
            cursor = page["next_after"]
        assert events[0]["kind"] == "RUN_STATUS"
        assert events[0]["payload"] == {"status": "created", "manifest_hash": result["manifest_hash"]}
        assert result["comparison"]["manifest_hash"] == result["manifest_hash"]
        assert client.get(f"{RUNS}/{item['run_id']}").json()["manifest_hash"] == result["manifest_hash"]
        steps = [e for e in events if e["kind"] == "POLICY_STEP"]
        assert len(steps) == 120
        assert all(e["payload"]["reason"] for e in steps)
        decisions = [e["payload"] for e in events if e["kind"] == "DECISION_RECORDED"]
        assert all(d["actor"] == "policy:" + item["policy"] for d in decisions)
        if item["policy"] == "FIXED":
            assert not decisions
            assert all(step["payload"]["action"] is None for step in steps)
            assert not any(event["kind"] == "DECISION_EXECUTION" for event in events)
        if item["policy"] == policy:
            chosen = {d["decision_id"] for d in decisions if d["kind"] == kind}
            assert any(e["kind"] == "DECISION_EXECUTION" and e["payload"]["decision_id"] in chosen
                       and e["payload"]["execution_status"] == "applied" for e in events)
        if scenario == "a7-overload":
            assert not any(d["kind"] == "HOLD" for d in decisions)
        assert sum(d["kind"] == "DISPATCH_RESERVE" for d in decisions) <= 1
    if scenario == "a7-headway":
        repeat = client.post(GROUPS, json=payload, headers={"Idempotency-Key": "independent"}).json()
        other = client.get(f"{GROUPS}/{repeat['id']}").json()
        assert other["manifest_hash"] == result["manifest_hash"]
        assert other["runs"][0]["run_id"] != result["runs"][0]["run_id"]

        def comparable(result):
            return [{key: val for key, val in row.items() if key not in ("run_id", "completed_at")}
                    for row in result["comparison"]["runs"]]

        assert comparable(other) == comparable(result)


@pytest.mark.parametrize("mode,failure,rate,coverage", [
    ("door", False, 0, "complete"), ("fare_complete", True, 0, "complete"),
    ("fare_partial", True, 0.3, "partial"), ("fare_partial", False, 0.3, "complete"),
    ("sensor_failure", False, 0, "unavailable"),
])
def test_a8_modes_and_replay(client, monkeypatch, mode, failure, rate, coverage):
    body = {"scenario_id": seed.SCENARIO_ID, "seed": 42, "policy": "HEADWAY", "overrides": {
        "observation_mode": mode, "fare_miss_rate": rate, "door_counter_failure": failure,
    }}
    response = client.post(RUNS, json=body)
    assert response.status_code == 201, response.text
    run = response.json()
    RunDTO.model_validate(run)
    assert run["run_mode"] == "manual" and run["executed_policy"] is None
    assert run["observation_mode"] == mode
    other = client.post(RUNS, json={**body, "policy": "FIXED"}).json()
    assert run["manifest_hash"] == other["manifest_hash"]
    path = RUNS + "/" + run["id"]
    snapshot = client.post(path + "/advance", json={"simulation_seconds": 1800}).json()
    assert snapshot["measurements"] and any(v["position"] for v in snapshot["vehicles"])
    loads = {}
    for row in snapshot["measurements"]:
        MeasurementDTO.model_validate(row)
        info = row["observation"]
        assert info["coverage"] == coverage
        if coverage == "complete":
            key = row["trip_id"]
            loads[key] = loads.get(key, 0) - row["alightings"]["value"] + row["boardings"]["value"]
            assert 0 <= loads[key] == row["load_after"]["value"] <= 70
            if mode == "fare_complete":
                assert info["fare_entries"] == row["boardings"]["value"]
                assert info["fare_exits"] == row["alightings"]["value"]
            if mode == "fare_partial":
                assert info["primary_source"] == "door_counters"
                assert info["fare_entries"] <= row["boardings"]["value"]
        else:
            assert row["load_after"]["value"] is None and snapshot["data_quality"] == "low"
            assert row["boardings"]["value"] is None
            assert row["boardings"]["lower"] == info["fare_entries"]
    if coverage != "complete":
        assert client.get(path + "/demand-estimates").json() == []
        assert all(row["passengers_per_hour"]["value"] is None for row in snapshot["estimates"])
        recommendations = client.get(path + "/recommendations").json()["items"]
        assert not any("N_req =" in text for item in recommendations for text in item["constraints"])
    events = client.get(path + "/events?limit=500").json()
    assert any(e["kind"] == "ENTRY" for e in events["items"]) == mode.startswith("fare")
    wire = json.dumps([snapshot, events, run])
    assert not any(word in wire for word in ("session", "card_id", "passenger_id", "event_id", "phone"))
    monkeypatch.setattr(main, "run_service", RunService())
    assert client.get(path + "/snapshot").json() == snapshot


def test_a8_invalid_modes_and_manifest(client):
    body = {"scenario_id": seed.SCENARIO_ID, "seed": 42, "policy": "FIXED"}
    assert client.post(RUNS, json={**body, "run_mode": "automatic"}).status_code == 422
    for bad in ({"fare_miss_rate": 0.5}, {"observation_mode": "unknown"},
                {"observation_mode": "fare_partial", "fare_miss_rate": 1.1}):
        assert client.post(RUNS, json={**body, "overrides": bad}).status_code == 422
    hashes = {client.post(RUNS, json={**body, "overrides": overrides}).json()["manifest_hash"]
              for overrides in ({}, {"observation_mode": "fare_complete"},
                                {"observation_mode": "fare_partial", "fare_miss_rate": 0.1},
                                {"observation_mode": "fare_partial", "fare_miss_rate": 0.2})}
    assert len(hashes) == 4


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
    paused_step = client.post(f"{path}/advance", json={"simulation_seconds": 60})
    assert paused_step.status_code == 200
    assert paused_step.json()["status"] == "paused"
    paused_snapshot = Snapshot.model_validate(paused_step.json())
    assert (paused_snapshot.simulation_time - snapshot.simulation_time).total_seconds() == 60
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

def test_dispatch_decisions_are_idempotent_and_reserve_is_claimed_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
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

    monkeypatch.setattr(main, "run_service", RunService())
    assert submit(winner).json() == accepted
    next_step = client.post(f"{path}/advance", json={"simulation_seconds": 1}).json()
    assert next_step["measurements"][:len(before["measurements"])] == before["measurements"]
    assert submit(winner).json() == accepted
    events = client.get(f"{path}/events", params={"limit": 500}).json()["items"]
    executions = [item for item in events if item["kind"] == "DECISION_EXECUTION"]
    assert len(executions) == 1
    assert executions[0]["payload"]["execution_status"] == "applied"
    assert executions[0]["occurred_at"] == next_step["simulation_time"]


    with main.SessionLocal() as session:
        rows = session.scalars(select(DecisionRecord).where(DecisionRecord.run_id == before["run_id"])).all()
        assert sorted(row.execution_status for row in rows) == ["applied", "not_applicable"]


def test_persisted_contract_for_consecutive_runs_and_sse(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = yaml.safe_load(Path("contracts/openapi.yaml").read_text(encoding="utf8"))
    assert spec["paths"]["/api/v1/runs/{run_id}/stream"]["get"]["responses"]["200"]["content"] == {
        "text/event-stream": {"schema": {"type": "string"}},
    }
    live_paths = client.get("/openapi.json").json()["paths"]
    for endpoint, method, status in (
        ("/api/v1/runs/{run_id}/metrics", "get", "200"),
        ("/api/v1/comparisons", "post", "201"),
    ):
        live_response = live_paths[endpoint][method]["responses"][status]
        frozen_response = spec["paths"][endpoint][method]["responses"][status]
        header = live_response["headers"]["Content-Disposition"]
        assert header == frozen_response["headers"]["Content-Disposition"]
        assert header["required"] is True and header["schema"] == {"type": "string"}
        assert "application/json" in live_response["content"]
    completed = []
    for policy in (Policy.FIXED, Policy.HEADWAY, Policy.CAPACITY_AWARE):
        run = create(client, policy)
        assert run.config_version.startswith("a1-v1-")
        path = f"{RUNS}/{run.id}"
        start = client.post(f"{path}/control", json={"action": "run"})
        assert Run.model_validate(start.json()).status == "running"
        assert client.get(f"{path}/metrics").status_code == 409
        with main.SessionLocal() as session:
            assert session.get(RunMetricsRecord, run.id) is None
        first = client.post(f"{path}/advance", json={"simulation_seconds": 3600})
        assert first.status_code == 200, first.text
        snapshot = Snapshot.model_validate(first.json())
        monkeypatch.setattr(main, "run_service", RunService())
        assert Snapshot.model_validate(client.get(f"{path}/snapshot").json()) == snapshot

        last = client.post(f"{path}/advance", json={"simulation_seconds": 3600})
        assert Snapshot.model_validate(last.json()).status == "completed"
        assert client.get(f"{path}/stream", headers={"Last-Event-ID": "-1"}).status_code == 422
        whole = client.get(f"{path}/stream")
        assert whole.headers["content-type"].startswith("text/event-stream")
        frames = whole.text.strip().split("\n\n")
        for sequence, frame in enumerate(frames, start=1):
            event_id, kind, data = frame.splitlines()
            assert event_id == f"id: {sequence}"
            assert kind == "event: run_event"
            event = RunEvent.model_validate(json.loads(data.removeprefix("data: ")))
            assert (event.run_id, event.sequence) == (run.id, sequence)
        resumed = client.get(f"{path}/stream", headers={"Last-Event-ID": str(snapshot.sequence)})
        assert resumed.text.strip().split("\n\n") == frames[snapshot.sequence:]
        assert len(frames) == last.json()["sequence"]

        result = client.get(f"{path}/metrics")
        assert result.status_code == 200, result.text
        assert result.headers["content-type"] == "application/json"
        assert result.headers["content-disposition"] == f'attachment; filename="run-{run.id}.json"'
        result_model = RunMetrics.model_validate(result.json())
        assert result_model.passenger_wait_minutes > 0
        assert result_model.missed_first_boarding_ratio > 0
        assert result_model.bus_hours > 0
        with main.SessionLocal() as session:
            row = session.get(RunMetricsRecord, run.id)
            assert result_model == RunMetrics.model_validate(row, from_attributes=True)
        completed.append(run.id)

    url = "/api/v1/comparisons"
    assert client.post(url, json={"run_ids": completed[:2]}).status_code == 422
    unfinished = create(client, Policy.CAPACITY_AWARE)
    assert client.post(url, json={"run_ids": [*completed[:2], unfinished.id]}).status_code == 409
    other = client.post(RUNS, json={
        "scenario_id": seed.SCENARIO_ID, "policy": "CAPACITY_AWARE", "seed": 24, "overrides": {"capacity": 5},
    }).json()
    for _ in range(2):
        assert client.post(f'{RUNS}/{other["id"]}/advance', json={"simulation_seconds": 3600}).status_code == 200
    assert client.post(url, json={"run_ids": [*completed[:2], other["id"]]}).status_code == 409
    response = client.post(url, json={"run_ids": completed})
    assert response.status_code == 201, response.text
    comparison = Comparison.model_validate(response.json())
    assert response.headers["content-type"] == "application/json"
    assert response.headers["content-disposition"] == f'attachment; filename="comparison-{comparison.id}.json"'
    assert comparison.comparable and [item.run_id for item in comparison.runs] == completed
    with main.SessionLocal() as session:
        count = session.scalar(select(func.count()).select_from(ComparisonRunRecord).where(
            ComparisonRunRecord.comparison_id == comparison.id,
        ))
        assert count == 3


def test_sse_reconnect_after_live_disconnect(client: TestClient) -> None:
    path = f"{RUNS}/{create(client, Policy.FIXED).id}"

    async def first_frame(last_id: int | None = None) -> RunEvent:
        incoming: asyncio.Queue[Message] = asyncio.Queue()
        incoming.put_nowait({"type": "http.request"})
        frames = []

        async def send(message: Message) -> None:
            if message["type"] == "http.response.body" and message.get("body"):
                frames.append(message["body"].decode())
                incoming.put_nowait({"type": "http.disconnect"})

        cookie = client.cookies.get("akzhar_session")
        headers = [(b"cookie", f"akzhar_session={cookie}".encode())]
        if last_id is not None:
            headers.append((b"last-event-id", str(last_id).encode()))
        await asyncio.wait_for(main.app({
            "type": "http", "method": "GET", "scheme": "http", "path": f"{path}/stream",
            "query_string": b"", "headers": headers, "server": ("testserver", 80),
        }, incoming.get, send), timeout=5)
        return RunEvent.model_validate_json(frames[0].splitlines()[2].removeprefix("data: "))

    first = asyncio.run(first_frame())
    assert first.sequence == 1
    assert client.post(f"{path}/control", json={"action": "run"}).status_code == 200
    resumed = asyncio.run(first_frame(first.sequence))
    assert resumed.sequence == 2
    assert resumed.payload == {"status": "running"}


def test_failed_step_is_persisted_without_metrics(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    run = create(client, Policy.FIXED)
    path = f"{RUNS}/{run.id}"

    def fail(*_args: object) -> None:
        raise RuntimeError("simulator failure")

    monkeypatch.setattr(runs.Simulation, "advance", fail)
    failed = client.post(f"{path}/advance", json={"simulation_seconds": 1})
    assert failed.status_code == 500
    monkeypatch.setattr(main, "run_service", RunService())
    snapshot = Snapshot.model_validate(client.get(f"{path}/snapshot").json())
    assert snapshot.status == "failed"
    assert snapshot.simulation_time == run.simulation_time
    assert client.get(f"{path}/metrics").status_code == 409
    with main.SessionLocal() as session:
        assert session.get(RunMetricsRecord, run.id) is None


def test_geojson_import_preserves_ids_and_existing_run(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    scenario_id = "test-geojson-scenario"
    with main.SessionLocal.begin() as session:
        original = session.get(ScenarioRecord, seed.SCENARIO_ID)
        assert original is not None
        session.merge(ScenarioRecord(
            id=scenario_id, title=original.title, description=original.description,
            route_id=original.route_id, config=original.config,
        ))
    previous = create(client, Policy.FIXED, scenario_id)
    line = [[74.6, 42.8], [74.63, 42.84], [74.65, 42.8]]
    corridor = {
        "type": "FeatureCollection", "attribution": "Тестовые данные",
        "features": [
            {"type": "Feature", "id": "test-import-a", "geometry": {"type": "Point", "coordinates": line[0]},
             "properties": {"name": "Начало"}},
            {"type": "Feature", "id": "test-import-b", "geometry": {"type": "Point", "coordinates": line[-1]},
             "properties": {"name": "Конец"}},
            {"type": "Feature", "id": "test-import-route", "geometry": {"type": "LineString", "coordinates": line},
             "properties": {"name": "Тест", "direction_id": "test-import-direction",
                            "stop_ids": ["test-import-a", "test-import-b"]}},
        ],
    }
    parsed = Corridor.model_validate(corridor)
    for _ in range(2):
        with main.SessionLocal.begin() as session:
            import_corridor(session, parsed, scenario_id)
    network = client.get("/api/v1/network").json()
    route = next(item for item in network["routes"] if item["id"] == "test-import-route")
    assert route["geometry"]["coordinates"] == line
    assert [item["stop_id"] for item in route["stop_sequence"]] == ["test-import-a", "test-import-b"]
    assert route["provenance"] == "verified"
    imported = create(client, Policy.FIXED, scenario_id)
    assert imported.manifest_hash != previous.manifest_hash
    assert imported.config_version != previous.config_version
    monkeypatch.setattr(main, "run_service", RunService())
    for run, stop_id in [(previous, "stop-intermediate-provisional"), (imported, "test-import-b")]:
        response = client.post(f"{RUNS}/{run.id}/advance", json={"simulation_seconds": 60})
        assert response.status_code == 200, response.text
        bus = response.json()["vehicles"][0]
        assert bus["next_stop_id"] == stop_id
        if run == imported:
            assert bus["position"]["latitude"] > line[0][1]
    corridor["features"][0]["geometry"]["coordinates"] = [181, 20]
    with pytest.raises(ValidationError):
        Corridor.model_validate(corridor)
    parsed.features[-1].properties.stop_ids.reverse()
    with pytest.raises(ValueError, match="Порядок остановок"), main.SessionLocal.begin() as session:
        import_corridor(session, parsed)
