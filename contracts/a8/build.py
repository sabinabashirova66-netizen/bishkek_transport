"""Enrich the live A8 schema with the examples used by B8."""

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).parent


def preview():
    api = yaml.safe_load((ROOT.parent / "openapi.yaml").read_text(encoding="utf-8"))
    schemas = api["components"]["schemas"]
    post = api["paths"]["/api/v1/runs"]["post"]
    examples = json.loads((ROOT / "examples.json").read_text(encoding="utf-8"))
    post["requestBody"]["content"]["application/json"]["example"] = examples["request"]
    for status in ("201", "422"):
        post["responses"][status]["content"]["application/json"]["example"] = examples[status]
    schemas["StopMeasurement"]["examples"] = list(examples["measurements"].values())
    api.pop("x-examples", None)
    return api


if __name__ == "__main__":
    (ROOT / "openapi.yaml").write_text(
        yaml.safe_dump(preview(), sort_keys=False, allow_unicode=True, width=120), encoding="utf-8",
    )
