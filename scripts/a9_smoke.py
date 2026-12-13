"""Run both automatic experiments against the local Compose API."""

import time
from uuid import uuid4

from scripts.a7_smoke import journal_pages, request

BASE = "http://127.0.0.1:8000"


def main():
    for scenario, policy, kind in (("a7-headway", "HEADWAY", "HOLD"),
                                   ("a7-overload", "CAPACITY_AWARE", "DISPATCH_RESERVE")):
        payload = {"scenario_id": scenario, "seed": 42}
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
        assert group["manifest_hash"] == group["comparison"]["manifest_hash"]
        assert request(BASE, "/experiment-groups", payload, 202, key)[0] == group
        for item in group["runs"]:
            events = list(journal_pages(BASE, "/runs/" + item["run_id"]))
            steps = [e for e in events if e["kind"] == "POLICY_STEP"]
            assert len(steps) == 120 and all(e["payload"]["reason"] for e in steps)
            actions = [e["payload"] for e in events if e["kind"] == "DECISION_RECORDED"]
            if item["policy"] == "FIXED":
                assert not actions
            if item["policy"] == policy:
                ids = {action["decision_id"] for action in actions if action["kind"] == kind}
                assert any(e["kind"] == "DECISION_EXECUTION" and e["payload"]["decision_id"] in ids
                           and e["payload"]["execution_status"] == "applied" for e in events)
        print(scenario, group["id"], kind, flush=True)


if __name__ == "__main__":
    main()
