import json
from pathlib import Path

from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.schemas import Recommendation, Snapshot

ROOT = Path(__file__).resolve().parents[2]


def test_health_and_pending_contract() -> None:
    client = TestClient(app)
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    pending = client.get("/api/v1/runs/run-demo/snapshot")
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
