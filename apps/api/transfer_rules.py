"""Donor line protection rules for cross-line bus transfers using public observations only."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from apps.api.estimator import timestamp
from apps.api.scenario_config import ScenarioConfig, TransferConfig

if TYPE_CHECKING:
    from apps.api.simulation import Simulation, _Bus

FRESH_WINDOW = timedelta(minutes=15)
OVERLOAD_RATIO = 0.90
EPSILON = 1e-9


def _field(transfer_config: TransferConfig | Mapping[str, Any] | None, name: str) -> Any:
    if transfer_config is None:
        return None
    if isinstance(transfer_config, Mapping):
        return transfer_config.get(name)
    return getattr(transfer_config, name, None)


def donor_block(
    donor: Simulation,
    bus: _Bus | str | None,
    trip_id: str | None,
    transfer_config: TransferConfig | Mapping[str, Any] | None,
) -> str | None:
    """Return a Russian rejection reason if removing a bus from donor violates protection rules."""
    minimum_raw = _field(transfer_config, "minimum_source_vehicles")
    minimum = int(minimum_raw) if isinstance(minimum_raw, int) and not isinstance(minimum_raw, bool) else 1
    vehicle_id = bus if isinstance(bus, str) else (bus.id if bus is not None else "")
    base = donor.base_transfer_block(vehicle_id, trip_id, minimum)
    if base is not None:
        return base
    if transfer_config is None:
        return None

    max_headway = _field(transfer_config, "max_donor_headway_seconds")
    if isinstance(max_headway, (int, float)) and not isinstance(max_headway, bool):
        remaining = donor.deployed_count() - donor.pending_transfers() - 1
        if remaining <= 0 or donor.cycle_seconds / remaining > float(max_headway):
            return "Защита донора: интервал исходной линии после перевода превысит допустимый."

    max_load = _field(transfer_config, "max_donor_load_ratio")
    if isinstance(max_load, (int, float)) and not isinstance(max_load, bool):
        load_ratio = current_donor_load_ratio(donor)
        if load_ratio is not None and load_ratio > float(max_load):
            return "Защита донора: загрузка исходной линии превысила допустимую."

    if has_capacity_risk(donor):
        return "Защита донора: на исходной линии зафиксирован риск нехватки мест (CAPACITY_RISK)."

    return None


def has_donor_overload(donor: Simulation) -> bool:
    """Return True if the donor line has CAPACITY_RISK or public load >= 90%."""
    if has_capacity_risk(donor):
        return True
    load_ratio = current_donor_load_ratio(donor)
    return load_ratio is not None and load_ratio + EPSILON >= OVERLOAD_RATIO


def has_capacity_risk(donor: Simulation) -> bool:
    """Check whether donor has an active CAPACITY_RISK alert from public observations."""
    now = timestamp(donor.second)
    return any(alert.kind == "CAPACITY_RISK" for alert in donor.observations.estimator.capacity_alerts(now))


def current_donor_load_ratio(donor: Simulation) -> float | None:
    """Compute current maximum public load ratio on donor without inspecting hidden queues."""
    capacity = donor.config.capacity
    if capacity <= 0:
        return None
    now = timestamp(donor.second)
    max_ratio: float | None = None

    for gps in donor.gps():
        if gps.trip_id is None:
            continue
        vehicle = donor.observations.estimator.vehicle(gps, capacity, donor.second)
        if vehicle.load.value is not None:
            ratio = vehicle.load.value / capacity
            max_ratio = ratio if max_ratio is None else max(max_ratio, ratio)

    terminal_id = donor.stop_ids[-1] if donor.stop_ids else None
    latest_by_stop: dict[str, tuple[float, bool]] = {}
    for item in donor.observations.estimator.full_route_measurements:
        if item.stop_id == terminal_id or item.arrival_at > now:
            continue
        if now - item.arrival_at >= FRESH_WINDOW:
            continue
        conflict = item.observation is not None and item.observation.agreement == "conflict"
        if conflict or item.load_after.value is None:
            latest_by_stop.pop(item.stop_id, None)
            continue
        latest_by_stop[item.stop_id] = (item.load_after.value / capacity, True)

    for ratio, _ in latest_by_stop.values():
        max_ratio = ratio if max_ratio is None else max(max_ratio, ratio)

    return max_ratio


def has_smart_transfer_rules(config: ScenarioConfig) -> bool:
    """Return True when any opt-in smart dispatch field is enabled on the scenario."""
    transfer = config.transfer
    if transfer is None:
        return False
    return any(
        value is not None
        for value in (
            config.peak_end_second,
            config.cabin_wave_drop_ratio,
            transfer.max_donor_headway_seconds,
            transfer.max_donor_load_ratio,
            transfer.return_after_normal_trips,
            transfer.destination_reserve_vehicles,
        )
    ) or bool(transfer.return_on_donor_overload)
