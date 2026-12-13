"""Build the A8 preview from the checked-in A7 contract without modifying it."""

import json
from pathlib import Path

import yaml

from contracts.a8.draft import Config, CreateDTO, MeasurementDTO, RunDTO, ScenarioDTO

ROOT = Path(__file__).parent


def preview():
    api = yaml.safe_load((ROOT.parent / "openapi.yaml").read_text(encoding="utf-8"))
    api["info"].update(version="1.1.0-draft", description="Проект A8 для согласования. Сервер A7 не изменён.")
    schemas = api["components"]["schemas"]
    for name, dto in (("Scenario", ScenarioDTO), ("RunCreate", CreateDTO),
                      ("Run", RunDTO), ("StopMeasurement", MeasurementDTO)):
        schema = dto.model_json_schema(ref_template="#/components/schemas/{model}")
        for key, definition in schema.pop("$defs", {}).items():
            schemas.setdefault(key, definition)
        schemas[name] = {**schema, "title": name}
    overrides = {key: {k: v for k, v in spec.items() if k != "default"}
                 for key, spec in Config.model_json_schema()["properties"].items()
                 if key not in ("route_id", "version", "status")}
    schemas["RunOverrides"] = {"type": "object", "properties": overrides, "additionalProperties": False}
    for name in ("Run", "RunCreate"):
        schemas[name]["properties"]["overrides"] = {"$ref": "#/components/schemas/RunOverrides"}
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
