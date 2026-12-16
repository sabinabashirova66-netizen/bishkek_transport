"""Run both automatic experiments against the local Compose API."""

from argparse import ArgumentParser
import json
from pathlib import Path
import time
from uuid import uuid4

from scripts.a7_smoke import journal_pages, request

BASE = "http://127.0.0.1:8000"
SCENARIOS = (("a7-headway", "HEADWAY", "HOLD"), ("a7-overload", "CAPACITY_AWARE", "DISPATCH_RESERVE"))
PRIVATE_FIELDS = {"queue", "queues", "passenger_id", "passengers", "passenger_list", "session", "session_id", "card_id"}


def public_only(value):
    if isinstance(value, dict):
        assert not (PRIVATE_FIELDS & value.keys()), PRIVATE_FIELDS & value.keys()
        for item in value.values():
            public_only(item)
    elif isinstance(value, list):
        for item in value:
            public_only(item)


def verify_result(group):
    path = "/experiment-groups/" + group["id"]
    result, headers = request(BASE, path + "/export")
    assert result == group["comparison"]
    assert headers["content-disposition"] == f'attachment; filename="comparison-{result["id"]}.json"'
    for metrics in result["runs"]:
        assert request(BASE, f'/runs/{metrics["run_id"]}/metrics')[0] == metrics
    assert group["manifest_hash"] == result["manifest_hash"]


def run_experiment(scenario, policy, kind, mode):
    payload = {"scenario_id": scenario, "seed": 42, "overrides": {
        "observation_mode": mode,
        "door_counter_failure": mode == "fare_complete",
    }}
    key = {"Idempotency-Key": str(uuid4())}
    created, _ = request(BASE, "/experiment-groups", payload, 202, key)
    path = "/experiment-groups/" + created["id"]
    for _ in range(240):
        group, _ = request(BASE, path)
        assert group["status"] != "failed"
        if group["status"] == "completed":
            break
        time.sleep(0.5)
    else:
        raise TimeoutError(scenario)
    assert group["comparison"]["run_mode"] == "automatic"
    verify_result(group)
    assert request(BASE, "/experiment-groups", payload, 202, key)[0] == group
    fingerprints = {}
    source = "fare" if mode == "fare_complete" else "door_counters"
    for item in group["runs"]:
        run_path = "/runs/" + item["run_id"]
        snapshot, _ = request(BASE, run_path + "/snapshot")
        assert snapshot["status"] == "completed" and snapshot["measurements"]
        public_only(snapshot)
        loads = {}
        for row in snapshot["measurements"]:
            assert row["observation"]["primary_source"] == source
            trip = row["trip_id"]
            loads[trip] = loads.get(trip, 0) - row["alightings"]["value"] + row["boardings"]["value"]
            assert loads[trip] == row["load_after"]["value"] and loads[trip] >= 0
        events = list(journal_pages(BASE, run_path))
        public_only(events)
        steps = [e for e in events if e["kind"] == "POLICY_STEP"]
        assert len(steps) == 120 and all(e["payload"]["reason"] for e in steps)
        actions = [e["payload"] for e in events if e["kind"] == "DECISION_RECORDED"]
        if item["policy"] == "FIXED":
            assert not actions
        if item["policy"] == policy:
            ids = {action["decision_id"] for action in actions if action["kind"] == kind}
            assert any(e["kind"] == "DECISION_EXECUTION" and e["payload"]["decision_id"] in ids
                       and e["payload"]["execution_status"] == "applied" for e in events)
        fingerprints[item["policy"]] = [(e["occurred_at"], e["payload"]["action"], e["payload"]["reason"]) for e in steps]
    metrics = [{k: v for k, v in row.items() if k not in ("run_id", "completed_at")}
               for row in group["comparison"]["runs"]]
    print(scenario, mode, group["id"], kind, flush=True)
    return group, (metrics, fingerprints)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path)
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--release", action="store_true", help="Verify both sources and repeat each card experiment")
    args = parser.parse_args()
    if args.verify:
        for group in json.loads(args.verify.read_text(encoding="utf-8")):
            assert request(BASE, "/experiment-groups/" + group["id"])[0] == group
            verify_result(group)
            scenario = group["inputs"]["scenario_id"]
            path = f"/runs?scenario_id={scenario}&status=completed&run_mode=automatic&limit=2"
            seen = set()
            cursor = None
            while True:
                suffix = "&after=" + cursor if cursor else ""
                page = request(BASE, path + suffix)[0]
                for row in page["items"]:
                    if row["experiment_group_id"] == group["id"]:
                        assert row["manifest_hash"] == group["manifest_hash"]
                        seen.add(row["id"])
                cursor = page["next_after"]
                if cursor is None:
                    break
            assert seen == {item["run_id"] for item in group["runs"]}
            print("Restored catalog, metrics and export:", group["id"], flush=True)
        return
    results = []
    for scenario, policy, kind in SCENARIOS:
        group, _ = run_experiment(scenario, policy, kind, "door")
        results.append(group)
        if args.release:
            first, fingerprint = run_experiment(scenario, policy, kind, "fare_complete")
            repeat, repeated = run_experiment(scenario, policy, kind, "fare_complete")
            assert first["manifest_hash"] == repeat["manifest_hash"] != group["manifest_hash"]
            assert first["id"] != repeat["id"] and fingerprint == repeated
            results.extend((first, repeat))
    if args.save:
        args.save.write_text(json.dumps(results), encoding="utf-8")


if __name__ == "__main__":
    main()
