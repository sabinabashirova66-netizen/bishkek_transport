from dataclasses import replace
from datetime import UTC, datetime

import pytest

from apps.api import simulation
from apps.api.experiment import BASE_PARAMETERS, PRESETS, select_action
from apps.api.models import RunRecord
from apps.api.runs import MODEL_VERSION, _LiveRun
from apps.api.schemas import Policy
from apps.api.seed import DIRECTION_ID, STOPS


def test_hidden_unserved_demand_cannot_change_policy_with_identical_observations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    preset = PRESETS[1]
    config = {
        "status": "illustrative", "version": "a6-v1", "route_id": "route-31-provisional",
        **BASE_PARAMETERS, "demand_passengers_per_hour": preset.demand_levels[0],
    }
    record = RunRecord(
        id="00000000-0000-0000-0000-000000000001", scenario_id=preset.id, seed=42,
        model_version=MODEL_VERSION, policy=Policy.CAPACITY_AWARE.value,
        config_version="test", created_at=datetime.now(UTC),
        parameters={
            "config": config, "direction_id": DIRECTION_ID, "geometry": None,
            "stops": [(stop_id, lon, lat) for stop_id, _, lon, lat in STOPS],
            "hold_stops": [STOPS[1][0]], "turnbacks": [], "input_hash": "test", "overrides": {},
        },
    )
    build_manifest = simulation._manifest

    def make_run(passengers: int) -> _LiveRun:
        def manifest(*args):
            base = build_manifest(*args)
            demand = tuple(simulation._SimPassenger(0, 0, 2, index) for index in range(passengers))
            return replace(base, demand=demand, digest=f"fixture-{passengers}")

        monkeypatch.setattr(simulation, "_manifest", manifest)
        return _LiveRun(record)

    smaller = make_run(1000)
    larger = make_run(1500)
    for _ in range(20):
        smaller.advance(30)
        larger.advance(30)
        assert smaller.snapshot() == larger.snapshot()
        assert smaller.recommendations() == larger.recommendations()
    assert smaller.simulation.manifest_hash != larger.simulation.manifest_hash
    assert smaller.simulation._generated != larger.simulation._generated
    items = smaller.recommendations().items
    action = select_action(Policy.CAPACITY_AWARE, items)
    assert action is not None and action.kind == "DISPATCH_RESERVE"
    assert select_action(Policy.HEADWAY, items) is None
    assert select_action(Policy.FIXED, items) is None
    with pytest.raises(ValueError, match="completed run"):
        smaller.simulation.research_metrics([], set())
