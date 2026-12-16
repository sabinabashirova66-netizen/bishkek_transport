"""Acceptance tests for the proposed A8 wire format, independent of the A7 server."""

import json

import pytest
import yaml
from pydantic import ValidationError

from apps.api.scenario_config import ScenarioConfig
from apps.api.schemas import ApiError, Run, StopMeasurement
from contracts.a8.build import ROOT, preview
from contracts.a8.draft import Config, CreateDTO, MeasurementDTO, RunDTO

EX = json.loads((ROOT / "examples.json").read_text(encoding="utf-8"))
BASE = (ROOT.parents[1] / "apps/api/scenario.json").read_bytes()


def test_preview_is_current_and_references_resolve():
    api = yaml.safe_load((ROOT / "openapi.yaml").read_text(encoding="utf-8"))
    assert api == preview()

    def walk(value):
        if isinstance(value, dict):
            if "$ref" in value:
                target = api
                for part in value["$ref"].split("/")[1:]:
                    target = target[part]
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(api)


def test_legacy_parameters_and_explicit_manual_mode():
    config = Config.model_validate_json(BASE)
    assert config.manifest_parameters() == ScenarioConfig.model_validate_json(BASE).manifest_parameters()
    assert CreateDTO(scenario_id="a7-headway", policy="FIXED", seed=42).run_mode == "manual"
    run = RunDTO.model_validate(EX["201"])
    Run.model_validate(EX["201"])
    assert run.executed_policy is None
    with pytest.raises(ValidationError):
        RunDTO.model_validate({**EX["201"], "executed_policy": "HEADWAY"})
    with pytest.raises(ValidationError):
        CreateDTO.model_validate({**EX["request"], "run_mode": "automatic"})


def test_simulation_inputs_and_error_example():
    base = Config.model_validate_json(BASE)
    request = CreateDTO.model_validate(EX["request"])
    config = base.apply(request)
    assert config.fare_miss_rate == 0.2 and config.door_counter_failure
    assert config.manifest_parameters()["observation_mode"] == "fare_partial"
    assert config.manifest_parameters()["fare_miss_rate"] == 0.2
    with pytest.raises(ValidationError):
        base.apply(CreateDTO.model_validate(EX["invalid_request"]))
    assert ApiError.model_validate(EX["422"]).code == "422"


@pytest.mark.parametrize("rate", [-0.01, 1.01, True, "0.5", float("nan")])
def test_invalid_rates(rate):
    config = Config.model_validate_json(BASE)
    with pytest.raises(ValidationError):
        config.apply(CreateDTO.model_validate({**EX["request"], "overrides": {
            "observation_mode": "fare_partial", "fare_miss_rate": rate,
        }}))


@pytest.mark.parametrize("name", EX["measurements"])
def test_observation_examples(name):
    raw = EX["measurements"][name]
    StopMeasurement.model_validate(raw)
    m = MeasurementDTO.model_validate(raw)
    if m.observation.coverage == "complete":
        assert m.load_after.value == 10 - m.alightings.value + m.boardings.value == 13
    else:
        assert m.load_after.value is None
        with pytest.raises(ValidationError):
            MeasurementDTO.model_validate({**raw, "load_after": {**raw["load_after"], "value": 0}})
    with pytest.raises(ValidationError):
        MeasurementDTO.model_validate({**raw, "observation": {**raw["observation"], "session_id": "test"}})


def test_inconsistent_counts_cannot_be_marked_consistent():
    raw = EX["measurements"]["partial_with_doors"]
    with pytest.raises(ValidationError):
        MeasurementDTO.model_validate({**raw, "observation": {**raw["observation"], "fare_entries": 6}})


def test_partial_zero_is_only_a_lower_bound():
    raw = EX["measurements"]["partial_without_doors"]
    result = MeasurementDTO.model_validate({
        **raw, "observation": {**raw["observation"], "fare_exits": 0},
        "alightings": {**raw["alightings"], "lower": 0},
    })
    assert result.alightings.lower == 0 and result.alightings.value is None
    assert result.load_after.value is None
