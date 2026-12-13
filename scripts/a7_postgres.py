"""Verify A7 across a restart of a dedicated local Compose project."""

import json
import subprocess
from uuid import UUID

from scripts.a7_smoke import journal_pages, request, smoke

BASE = "http://127.0.0.1:8000"
PROJECT = "akzhar13a7"


def compose(*args):
    return subprocess.check_output(
        ["docker", "compose", "-p", PROJECT, *args], text=True, encoding="utf-8",
    ).strip()


def rows(query):
    output = compose("exec", "-T", "db", "sh", "-c",
                     'exec psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"',
                     "check", query)
    return [json.loads(line) for line in output.splitlines()]


def collect(saved, comparisons):
    result = {}
    for path, (snapshot, metrics, _) in saved.items():
        run_id = UUID(path.split("/")[-1])
        assert request(BASE, path + "/snapshot")[0] == snapshot
        data, headers = request(BASE, path + "/metrics")
        assert data == metrics
        assert headers["content-disposition"] == f'attachment; filename="run-{run_id}.json"'
        events = list(journal_pages(BASE, path))
        assert [e["sequence"] for e in events] == list(range(1, snapshot["sequence"] + 1))
        decisions = rows(f"SELECT row_to_json(d) FROM decisions d WHERE run_id='{run_id}' ORDER BY id")
        recorded = [e["payload"]["decision_id"] for e in events if e["kind"] == "DECISION_RECORDED"]
        executed = [e["payload"]["decision_id"] for e in events if e["kind"] == "DECISION_EXECUTION"
                    and e["payload"]["execution_status"] == "applied"]
        assert recorded == executed == [d["id"] for d in decisions]
        assert all(d["execution_status"] == "applied" for d in decisions)
        result[path] = (events, decisions)
        print(run_id, len(events), recorded, flush=True)
    assert sum(len(d) for _, d in result.values()) == 2
    for ids, original in comparisons:
        cid = UUID(original["id"])
        linked = rows(f"SELECT to_json(run_id) FROM comparison_runs WHERE comparison_id='{cid}' ORDER BY run_id")
        assert linked == sorted(ids)
        [row] = rows(f"SELECT row_to_json(c) FROM comparisons c WHERE id='{cid}'")
        assert all(row[key] == original[key] for key in ("id", "scenario_id", "seed", "manifest_hash"))
        result[str(cid)] = row
        print(original["scenario_id"], cid, flush=True)
    return result


def main():
    assert compose("port", "api", "8000").endswith(":8000")
    saved, comparisons = smoke(BASE)
    before = collect(saved, comparisons)
    compose("stop", "api", "db")
    compose("up", "--wait", "--no-build", "db", "api")
    assert request(BASE, "/health")[0]["database"] == "ok"
    assert collect(saved, comparisons) == before
    for ids, original in comparisons:
        export, headers = request(BASE, "/comparisons", {"run_ids": ids}, status=201)
        assert headers["content-disposition"] == f'attachment; filename="comparison-{export["id"]}.json"'
        assert export.pop("id") != original["id"]
        assert export == {key: value for key, value in original.items() if key != "id"}
    print("PostgreSQL restart: snapshots, journals, decisions, comparisons and exports verified")


if __name__ == "__main__":
    main()
