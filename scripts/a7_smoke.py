"""Run the integrated API smoke against a clean local database or an existing Compose stack."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import lru_cache
from http.client import HTTPConnection
import json
from multiprocessing import get_context
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import time
from urllib.parse import urlsplit
from uuid import uuid4


POLICIES = ("FIXED", "HEADWAY", "CAPACITY_AWARE")
SCENARIOS = {"a7-headway": "HOLD", "a7-overload": "DISPATCH_RESERVE"}


@lru_cache
def dispatcher_cookie(base):
    credentials = {
        "username": "dispatcher",
        "password": os.getenv("AKZHAR_DISPATCHER_PASSWORD", "Akzhar-dispatch-demo"),
    }
    _, headers = request(base, "/session", credentials)
    return headers["set-cookie"].split(";", 1)[0]


def request(base, path, body=None, status=200, headers=None, *, conflict_ok=False, method=None):
    auth = {} if path in ("/health", "/network", "/scenarios", "/session") else {"Cookie": dispatcher_cookie(base)}
    target = urlsplit(base)
    connection = HTTPConnection(target.hostname, target.port, timeout=30)
    try:
        connection.request(
            method or ("GET" if body is None else "POST"), "/api/v1" + path,
            None if body is None else json.dumps(body),
            {"Content-Type": "application/json", **auth, **(headers or {})},
        )
        response = connection.getresponse()
        raw = response.read()
        if conflict_ok and response.status == 409:
            return None, {name.lower(): value for name, value in response.getheaders()}
        assert response.status == status, (path, response.status, raw)
        return json.loads(raw) if raw else None, {name.lower(): value for name, value in response.getheaders()}
    finally:
        connection.close()


def verify_stream(base, path, sequence):
    cursor = sequence - 3
    journal, _ = request(base, f"{path}/events?after={cursor}")
    target = urlsplit(base)
    connection = HTTPConnection(target.hostname, target.port, timeout=30)
    try:
        connection.request("GET", "/api/v1" + path + "/stream", headers={"Last-Event-ID": str(cursor), "Cookie": dispatcher_cookie(base)})
        response = connection.getresponse()
        assert response.status == 200
        assert response.getheader("Content-Type").startswith("text/event-stream")
        frames = response.read().decode("utf-8")
        ids = [int(value) for value in re.findall(r"^id: (\d+)$", frames, re.MULTILINE)]
        assert ids == [event["sequence"] for event in journal["items"]] == list(range(cursor + 1, sequence + 1))
        events = [json.loads(data) for data in re.findall(r"^data: (.+)$", frames, re.MULTILINE)]
        assert events == journal["items"]
    finally:
        connection.close()


def journal_pages(base, path):
    cursor = 0
    while True:
        page, _ = request(base, f"{path}/events?after={cursor}&limit=500")
        yield from page["items"]
        if page["next_after"] is None:
            break
        assert page["next_after"] > cursor
        cursor = page["next_after"]


def check_evidence(base, path, snapshot, options):
    trips = {item["trip_id"] for item in snapshot["measurements"]}
    refs = {ref for item in snapshot["alerts"] + options["items"] for ref in item["evidence_ids"]}
    assert refs and refs <= trips, (path, refs - trips)
    events = list(journal_pages(base, path))
    for kind in ("BOARD", "ALIGHT"):
        observed = {event["payload"]["trip_id"] for event in events if event["kind"] == kind}
        assert refs <= observed, (kind, refs - observed)
    print(f"{path}: {len(refs)} evidence trip IDs verified", flush=True)


def race_reserve(base, path, body):
    barrier = Barrier(2, timeout=10)

    def attempt(actor):
        payload = {**body, "actor": actor}
        key = {"Idempotency-Key": str(uuid4())}
        barrier.wait()
        result, _ = request(base, path + "/decisions", payload, 201, key, conflict_ok=True)
        return result, payload, key

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ["dispatcher-1", "dispatcher-2"]))
    winners = [row for row in results if row[0] is not None]
    assert len(winners) == 1, results
    remaining, _ = request(base, path + "/recommendations")
    assert not any(item["kind"] == "DISPATCH_RESERVE" and item["status"] == "available"
                   for item in remaining["items"])
    print("Reserve race: 201 + 409", flush=True)
    return winners[0]


def smoke(base):
    assert request(base, "/health")[0]["database"] == "ok"
    source = json.loads(Path("data/map/network.json").read_text(encoding="utf-8"))
    network, _ = request(base, "/network")
    assert network["version"] == source["version"]
    assert network["attribution"] == source["attribution"]
    routes = {item["id"]: item for item in network["routes"]}
    assert all(routes[item["id"]] == item for item in source["routes"])
    assert {"route-31u-training", "route-32u-training"} <= routes.keys()
    assert {item["id"]: item for item in network["stops"]} == {item["id"]: item for item in source["stops"]}
    assert network["approved_turnbacks"] == []
    assert len(network["road_segments"]["features"]) == len(source["road_segments"]["features"])
    catalog, _ = request(base, "/scenarios")
    assert SCENARIOS.keys() <= {item["id"] for item in catalog["items"]}
    for scenario in ("a7-overload-no-reserve", "a7-sensor-failure"):
        run, _ = request(base, "/runs", {"scenario_id": scenario, "seed": 42, "policy": "FIXED"}, status=201)
        path = "/runs/" + run["id"]
        snapshot, _ = request(base, path + "/advance", {"simulation_seconds": 1800})
        options, _ = request(base, path + "/recommendations")
        unavailable = {item["kind"] for item in options["items"] if item["status"] == "unavailable"}
        assert {"DISPATCH_RESERVE", "SHORT_TURN", "HOLD"} <= unavailable
        if scenario == "a7-sensor-failure":
            assert snapshot["measurements"]
            assert any(vehicle["position"] for vehicle in snapshot["vehicles"])
            assert all(row[field]["value"] is None for row in snapshot["measurements"]
                       for field in ("boardings", "alightings", "load_after"))
    saved = {}
    comparisons = []
    for scenario, kind in SCENARIOS.items():
        runs = []
        for policy in POLICIES:
            run, _ = request(
                base, "/runs", {"scenario_id": scenario, "seed": 42, "policy": policy}, status=201,
            )
            path = "/runs/" + run["id"]
            request(base, path + "/control", {"action": "run", "speed": 2})
            request(base, path + "/control", {"action": "pause"})
            snapshot, _ = request(base, path + "/snapshot")
            assert snapshot["status"] == "paused"
            request(base, path + "/metrics", status=409)
            decision = None
            if policy != "FIXED" and (kind, policy) in {
                ("HOLD", "HEADWAY"), ("DISPATCH_RESERVE", "CAPACITY_AWARE"),
            }:
                for _ in range(119):
                    snapshot, _ = request(base, path + "/advance", {"simulation_seconds": 60})
                    assert snapshot["status"] == "paused"
                    recommendations, _ = request(base, path + "/recommendations")
                    action = next((item for item in recommendations["items"]
                                   if item["kind"] == kind and item["status"] == "available"), None)
                    if action:
                        check_evidence(base, path, snapshot, recommendations)
                        body = {"recommendation_id": action["id"], "choice": "accept", "actor": "a7-smoke"}
                        key = {"Idempotency-Key": str(uuid4())}
                        if kind == "DISPATCH_RESERVE":
                            decision, body, key = race_reserve(base, path, body)
                        else:
                            decision, _ = request(base, path + "/decisions", body, status=201, headers=key)
                        repeat, _ = request(base, path + "/decisions", body, status=201, headers=key)
                        assert repeat["id"] == decision["id"]
                        request(base, path + "/decisions", {**body, "choice": "reject"}, status=409, headers=key)
                        break
                assert decision, (scenario, kind)
            while snapshot["status"] != "completed":
                snapshot, _ = request(base, path + "/advance", {"simulation_seconds": 3600})
            verify_stream(base, path, snapshot["sequence"])
            metrics, headers = request(base, path + "/metrics")
            assert headers["content-disposition"] == f'attachment; filename="run-{run["id"]}.json"'
            if decision:
                after = 0
                applied = False
                while True:
                    page, _ = request(base, f"{path}/events?after={after}&limit=500")
                    items = page["items"]
                    applied |= any(
                        event["kind"] == "DECISION_EXECUTION"
                        and event["payload"].get("decision_id") == decision["id"]
                        and event["payload"].get("execution_status") == "applied"
                        for event in items
                    )
                    if applied or len(items) < 500:
                        break
                    after = items[-1]["sequence"]
                assert applied, decision
            runs.append(run)
            journal, _ = request(base, f"{path}/events?after={snapshot['sequence'] - 3}")
            saved[path] = (snapshot, metrics, journal)
        ids = [run["id"] for run in runs]
        comparison, headers = request(base, "/comparisons", {"run_ids": ids}, status=201)
        assert comparison["comparable"] and comparison["seed"] == 42 and comparison["scenario_id"] == scenario
        assert {run["manifest_hash"] for run in runs} == {comparison["manifest_hash"]}
        assert {item["run_id"]: item for item in comparison["runs"]} == {
            run_id: saved["/runs/" + run_id][1] for run_id in ids
        }
        assert headers["content-disposition"] == f'attachment; filename="comparison-{comparison["id"]}.json"'
        comparisons.append((ids, comparison))
        print(f"{scenario}: {kind} applied, 3 persisted runs compared", flush=True)
    return saved, comparisons


def serve(database_url, port):
    os.environ["DATABASE_URL"] = database_url
    os.environ.setdefault("AKZHAR_DISPATCHER_PASSWORD", "Akzhar-dispatch-demo")
    import uvicorn

    uvicorn.run("apps.api.main:app", host="127.0.0.1", port=port, log_level="warning")


@contextmanager
def local_api(env):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    # Track the interpreter itself, including under the Windows venv launcher.
    server = get_context("spawn").Process(target=serve, args=(env["DATABASE_URL"], port))
    server.start()
    try:
        try:
            for _ in range(100):
                if not server.is_alive():
                    raise RuntimeError("API server exited during startup")
                try:
                    request(base, "/health")
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("API did not start within ten seconds")
            yield base
        finally:
            if server.is_alive():
                server.terminate()
            server.join(timeout=10)
            if server.is_alive():
                server.kill()
                server.join()
    finally:
        server.close()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="Run Playwright on the local build")
    parser.add_argument("--base-url", help="Use an already migrated local Compose API")
    args = parser.parse_args()
    if args.base_url:
        if args.browser:
            parser.error("--browser requires the temporary local database")
        parsed = urlsplit(args.base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1"} or parsed.path not in {"", "/"}:
            parser.error("--base-url must be an HTTP loopback origin")
        smoke(args.base_url)
        return

    with TemporaryDirectory(prefix="akzhar-a7-") as directory:
        database = Path(directory, "smoke.db").as_posix()
        env = {**os.environ, "DATABASE_URL": f"sqlite:///{database}"}
        for command in (
            ["alembic", "-c", "db/alembic.ini", "upgrade", "head"],
            ["apps.api.integration_seed"],
            ["apps.api.integration_seed"],
        ):
            subprocess.run([sys.executable, "-m", *command], env=env, check=True)
        with local_api(env) as base:
            saved, comparisons = smoke(base)
        with local_api(env) as base:
            for path, (snapshot, metrics, journal) in saved.items():
                assert request(base, path + "/snapshot")[0] == snapshot
                assert request(base, path + "/metrics")[0] == metrics
                assert request(base, f"{path}/events?after={snapshot['sequence'] - 3}")[0] == journal
            for ids, original in comparisons:
                restored, _ = request(base, "/comparisons", {"run_ids": ids}, status=201)
                for key in ("scenario_id", "seed", "manifest_hash", "comparable", "runs"):
                    assert restored[key] == original[key]
        print("Snapshots, journal, metrics and comparison match after API restart")
        if args.browser:
            with local_api(env) as base:
                for scenario in SCENARIOS:
                    subprocess.run(["node", "tests/frontend/b5-run.e2e.mjs"], check=True,
                                   env={**env, "B5_API_URL": base, "B5_SCENARIO_ID": scenario})


if __name__ == "__main__":
    main()
