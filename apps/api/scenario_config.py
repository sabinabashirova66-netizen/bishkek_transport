"""Validated inputs for the provisional one-direction scenario."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, model_validator

Mode = Literal["door", "fare_complete", "fare_partial", "sensor_failure"]

DomainId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=80)]
SCENARIO_ONLY = {
    "version", "status", "route_id", "reserve_constraints", "transfer",
    "peak_end_second", "cabin_wave_drop_ratio",
}


class ReserveVehicleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    length_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    route_passable: bool | None = None
    charge_percent: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    driver_available: bool | None = None
    driver_shift_end_second: int | None = Field(default=None, ge=0)


class ReserveConstraints(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    vehicles: dict[DomainId, ReserveVehicleConfig]
    max_vehicle_length_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    require_route_passable: bool = False
    energy_per_cycle_percent: float | None = Field(default=None, gt=0, le=100, allow_inf_nan=False)
    minimum_remaining_charge_percent: float = Field(default=0, ge=0, le=100, allow_inf_nan=False)
    require_driver: bool = False


class TransferConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    destination_route_id: DomainId
    stop_id: DomainId | None = None
    minimum_source_vehicles: PositiveInt
    destination_vehicles: PositiveInt
    destination_cycle_minutes: PositiveInt
    destination_demand: PositiveInt
    max_donor_headway_seconds: PositiveInt | None = None
    max_donor_load_ratio: float | None = Field(default=None, gt=0, le=1, allow_inf_nan=False)
    return_after_normal_trips: PositiveInt | None = None
    return_on_donor_overload: bool | None = None
    destination_reserve_vehicles: int | None = Field(default=None, ge=0)


class ScenarioConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["illustrative"]
    version: DomainId
    route_id: DomainId
    capacity: PositiveInt
    demand_passengers_per_hour: PositiveInt
    cycle_minutes: PositiveInt
    active_vehicles: PositiveInt
    reserve_vehicles: int = Field(ge=0)
    planning_load_ratio: float = Field(gt=0, le=1, allow_inf_nan=False)

    traffic_jitter_seconds: int = Field(default=90, ge=0, le=600)
    alternating_delay_seconds: int = Field(default=0, ge=0, le=600)
    door_counter_failure: bool = False
    observation_mode: Mode = "door"
    fare_miss_rate: float = Field(default=0, ge=0, le=1, allow_inf_nan=False)
    reserve_constraints: ReserveConstraints | None = None
    transfer: TransferConfig | None = None
    peak_end_second: int | None = Field(default=None, ge=1, le=7200)
    cabin_wave_drop_ratio: float | None = Field(default=None, gt=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_rate(self) -> "ScenarioConfig":
        if self.fare_miss_rate and self.observation_mode != "fare_partial":
            raise ValueError("Пропуски допустимы только для неполной регистрации")
        return self

    def apply_overrides(self, overrides: dict[str, float | int | str | bool]) -> "ScenarioConfig":
        if overrides.keys() - (set(ScenarioConfig.model_fields) - SCENARIO_ONLY):
            raise ValueError("Неизвестное или неизменяемое поле сценария")
        values = self.model_dump()
        if "observation_mode" in overrides:
            values["fare_miss_rate"] = 0
        return ScenarioConfig.model_validate({**values, **overrides})

    def manifest_parameters(self) -> dict[str, object]:
        # Preserve the original A5 digest for legacy configurations.
        return self.model_dump(exclude_defaults=True)

    def parameter_labels(self) -> dict[str, str]:
        return {
            "observation_mode": "Источник наблюдений",
            "fare_miss_rate": "Доля пропусков регистрации",
            "door_counter_failure": "Отказ дверных счётчиков",
            "alternating_delay_seconds": "Задержка, с",
            "capacity": "Вместимость автобуса, чел.",
            "demand_passengers_per_hour": "Сценарный спрос, чел./ч",
            "cycle_minutes": "Время оборота, мин.",
            "active_vehicles": "Автобусы на линии",
            "reserve_vehicles": "Резервные автобусы",
            "planning_load_ratio": "Плановая доля заполнения",
        }
