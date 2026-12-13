"""Review-only A8 DTOs. This module is never imported by the running API."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from apps.api.scenario_config import ScenarioConfig
from apps.api.schemas import Policy, Run, RunCreate, Scenario, StopMeasurement

Mode = Literal["door", "fare_complete", "fare_partial", "sensor_failure"]


class Config(ScenarioConfig):
    observation_mode: Mode = "door"
    fare_miss_rate: float = Field(default=0, ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_rate(self) -> Self:
        if self.fare_miss_rate and self.observation_mode != "fare_partial":
            raise ValueError("Пропуски задаются только для неполного карточного учёта")
        return self

    def apply(self, request: RunCreate) -> Self:
        allowed = set(type(self).model_fields) - {"version", "status", "route_id"}
        if request.overrides.keys() - allowed:
            raise ValueError("Неизвестное или неизменяемое поле")
        values = self.model_dump()
        if "observation_mode" in request.overrides:
            values["fare_miss_rate"] = 0
        return type(self).model_validate({**values, **request.overrides})


class ScenarioDTO(Scenario):
    defaults: Config


class CreateDTO(RunCreate):
    run_mode: Literal["manual"] = "manual"


class RunDTO(Run):
    run_mode: Literal["manual", "automatic"]
    executed_policy: Policy | None
    observation_mode: Mode
    fare_miss_rate: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def check_policy(self) -> Self:
        if self.executed_policy != (self.policy if self.run_mode == "automatic" else None):
            raise ValueError("Режим и исполненная политика не согласованы")
        return self


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    primary_source: Literal["door_counters", "fare", "none"]
    coverage: Literal["complete", "partial", "unavailable"]
    agreement: Literal["consistent", "conflict", "not_checked"]
    fare_entries: int | None = Field(ge=0)
    fare_exits: int | None = Field(ge=0)
    reason: str | None


class MeasurementDTO(StopMeasurement):
    model_config = ConfigDict(extra="forbid")
    observation: Observation

    @model_validator(mode="after")
    def check_quality(self) -> Self:
        obs = self.observation
        flows = (self.boardings, self.alightings)
        taps = (obs.fare_entries, obs.fare_exits)
        if any(t is None for t in taps) != all(t is None for t in taps):
            raise ValueError("Оба агрегата карты должны быть указаны вместе")
        if obs.coverage == "complete":
            if any(v.value is None or v.value < 0 or not v.value.is_integer()
                   or v.status != "measured" for v in (*flows, self.load_after)):
                raise ValueError("Полный учёт требует измеренных неотрицательных целых значений")
            if obs.primary_source == "door_counters" and obs.agreement == "consistent":
                if any(t is None or t > v.value for t, v in zip(taps, flows, strict=True)):
                    raise ValueError("Карточные регистрации превышают показания дверей")
        if obs.coverage == "unavailable" and (obs.primary_source != "none" or taps != (None, None)):
            raise ValueError("При отказе обоих источников нет регистраций")
        if obs.primary_source == "none" and obs.coverage != "unavailable":
            raise ValueError("Нет основного источника")
        if obs.coverage != "complete":
            load = self.load_after
            if (load.value is not None or load.status != "unavailable" or not obs.reason
                    or load.confidence not in ("low", "insufficient_data")):
                raise ValueError("При неполном учёте загрузка неизвестна")
            if any(v.value is not None or v.status != "unavailable" for v in flows):
                raise ValueError("Неполный поток не является измеренным числом")
        if obs.coverage == "partial":
            if obs.primary_source != "fare" or None in taps or tuple(v.lower for v in flows) != taps:
                raise ValueError("Границы потоков должны совпадать с числом регистраций")
        if obs.coverage == "complete" and obs.primary_source == "fare":
            if None in taps or tuple(v.value for v in flows) != taps:
                raise ValueError("Неверный карточный поток")
        return self
