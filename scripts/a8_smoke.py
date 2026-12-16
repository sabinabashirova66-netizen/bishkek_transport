"""Capture and verify A7 or A8 runs on the local Compose API across an upgrade."""

from argparse import ArgumentParser
import json
from pathlib import Path

from scripts.a7_smoke import journal_pages, request, smoke

BASE = "http://127.0.0.1:8000"


def capture(base):
    defaults = request(base, "/scenarios")[0]["items"]
    assert all("observation_mode" in item["defaults"] for item in defaults)
    result = {}
    for mode, failure in (("fare_complete", True), ("fare_partial", False),
                          ("fare_partial", True), ("sensor_failure", True)):
        body = {"scenario_id": "a7-overload", "policy": "HEADWAY", "seed": 42,
                "overrides": {"observation_mode": mode, "door_counter_failure": failure,
                              "fare_miss_rate": 0.25 if mode == "fare_partial" else 0}}
        run = request(base, "/runs", body, 201)[0]
        path = "/runs/" + run["id"]
        snapshot = request(base, path + "/advance", {"simulation_seconds": 1800})[0]
        rows = snapshot["measurements"]
        assert rows and any(v["position"] for v in snapshot["vehicles"])
        if mode == "sensor_failure" or (mode == "fare_partial" and failure):
            assert all(row["load_after"]["value"] is None for row in rows)
            assert snapshot["data_quality"] == "low"
        else:
            assert all(row["load_after"]["value"] is not None for row in rows)
        result[path] = [snapshot, list(journal_pages(base, path))]
        print(mode, failure, run["id"], len(rows))
    return result


def verify_legacy(base, data):
    saved, comparisons = data
    for path, (old, metrics, journal) in saved.items():
        current = request(base, path + "/snapshot")[0]
        for row in current["measurements"]:
            row.pop("observation", None)
        assert current == old, path
        assert request(base, path + "/metrics")[0] == metrics
        assert request(base, f"{path}/events?after={old['sequence'] - 3}")[0] == journal
    for ids, old in comparisons:
        current = request(base, "/comparisons", {"run_ids": ids}, 201)[0]
        assert all(current[k] == v for k, v in old.items() if k != "id")
    print("A7: six snapshots, metrics, event tails and two comparisons restored")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("save-a7", "check-a7", "save-a8", "check-a8"))
    parser.add_argument("file", type=Path)
    parser.add_argument("--base-url", default=BASE)
    args = parser.parse_args()
    if args.action.startswith("save"):
        with args.file.open("x", encoding="utf-8") as handle:
            json.dump(smoke(args.base_url) if args.action == "save-a7" else capture(args.base_url), handle)
    elif args.action == "check-a7":
        verify_legacy(args.base_url, json.loads(args.file.read_text(encoding="utf-8")))
    else:
        saved = json.loads(args.file.read_text(encoding="utf-8"))
        assert len(saved) == 4
        for path, (snapshot, events) in saved.items():
            assert request(args.base_url, path + "/snapshot")[0] == snapshot
            assert list(journal_pages(args.base_url, path)) == events
        print("A8: four snapshots and complete journals restored")


if __name__ == "__main__":
    main()
