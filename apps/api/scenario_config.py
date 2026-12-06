"""Validated inputs for the provisional one-direction scenario."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints

DomainId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=80)]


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

    def manifest_parameters(self) -> dict[str, object]:
        # Preserve the original A5 digest for legacy configurations.
        return self.model_dump(exclude_defaults=True)

    def parameter_labels(self) -> dict[str, str]:
        return {
            "capacity": "Вместимость автобуса, чел.",
            "demand_passengers_per_hour": "Сценарный спрос, чел./ч",
            "cycle_minutes": "Время оборота, мин.",
            "active_vehicles": "Автобусы на линии",
            "reserve_vehicles": "Резервные автобусы",
            "planning_load_ratio": "Плановая доля заполнения",
        }
