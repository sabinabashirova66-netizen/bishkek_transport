import json
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.schemas import Recommendation, Snapshot

ROOT = Path(__file__).resolve().parents[2]


def test_export_headers_in_both_openapi_documents() -> None:
    live = TestClient(app).get("/openapi.json").json()
    frozen = yaml.safe_load((ROOT / "contracts/openapi.yaml").read_text(encoding="utf-8"))
    for path, method, status, filename in (
        ("/api/v1/runs/{run_id}/metrics", "get", "200", "run-{run_id}.json"),
        ("/api/v1/comparisons", "post", "201", "comparison-{id}.json"),
    ):
        for spec in (live, frozen):
            response = spec["paths"][path][method]["responses"][status]
            assert "application/json" in response["content"]
            header = response["headers"]["Content-Disposition"]
            assert header["schema"]["type"] == "string"
            assert header["required"] is True
            assert filename in header["description"]


def test_health_contract() -> None:
    client = TestClient(app)
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_examples_and_no_hidden_queue() -> None:
    for name in ("normal-trip", "overload"):
        payload = json.loads((ROOT / "contracts" / "examples" / f"{name}.json").read_text(encoding="utf-8"))
        Snapshot.model_validate(payload)
        assert "queue" not in json.dumps(payload).lower()
        assert "passenger_list" not in json.dumps(payload).lower()
    recommendation = json.loads((ROOT / "contracts" / "examples" / "no-reserve.json").read_text(encoding="utf-8"))
    Recommendation.model_validate(recommendation)
    assert recommendation["status"] == "unavailable"
