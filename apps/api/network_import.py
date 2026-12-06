"""Import a supplied GeoJSON corridor into the v1 network catalog."""

import argparse
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.catalog import NETWORK_ID
from apps.api.database import SessionLocal
from apps.api.models import (
    DirectionRecord, NetworkRecord, RouteRecord, RouteStopRecord, ScenarioRecord, StopRecord,
)
from apps.api.route_geometry import RouteGeometry
from apps.api.scenario_config import DomainId, ScenarioConfig

Longitude = Annotated[float, Field(strict=True, ge=-180, le=180, allow_inf_nan=False)]
Latitude = Annotated[float, Field(strict=True, ge=-90, le=90, allow_inf_nan=False)]
Coordinates = tuple[Longitude, Latitude]
Name = Annotated[str, Field(min_length=1, max_length=200)]


class Point(BaseModel):
    type: Literal["Point"]
    coordinates: Coordinates


class LineString(BaseModel):
    type: Literal["LineString"]
    coordinates: list[Coordinates] = Field(min_length=2)


class StopProperties(BaseModel):
    name: Name


class RouteProperties(BaseModel):
    name: Name
    direction_id: DomainId
    stop_ids: list[DomainId] = Field(min_length=2)


class StopFeature(BaseModel):
    type: Literal["Feature"]
    id: DomainId
    geometry: Point
    properties: StopProperties


class RouteFeature(BaseModel):
    type: Literal["Feature"]
    id: DomainId
    geometry: LineString
    properties: RouteProperties


class Corridor(BaseModel):
    type: Literal["FeatureCollection"]
    attribution: str = Field(min_length=1)
    features: list[RouteFeature | StopFeature]


def import_corridor(session: Session, corridor: Corridor, scenario_id: str | None = None) -> None:
    routes = [feature for feature in corridor.features if isinstance(feature, RouteFeature)]
    stops = {feature.id: feature for feature in corridor.features if isinstance(feature, StopFeature)}
    if len(routes) != 1 or len(stops) != len(corridor.features) - 1 or routes[0].id in stops:
        raise ValueError("Требуются одно направление и остановки с уникальными ID")
    route = routes[0]
    stop_ids = route.properties.stop_ids
    if len(stop_ids) != len(stops) or set(stop_ids) != stops.keys():
        raise ValueError("Порядок остановок должен содержать каждый ID точки ровно один раз")
    RouteGeometry(route.geometry.coordinates, [stops[stop_id].geometry.coordinates for stop_id in stop_ids])
    scenario = session.get(ScenarioRecord, scenario_id) if scenario_id else None
    if scenario_id and scenario is None:
        raise ValueError("Сценарий для привязки не найден")

    network = session.get(NetworkRecord, NETWORK_ID)
    attribution = corridor.attribution.strip()
    if not attribution:
        raise ValueError("Укажите источник геоданных")
    if network is None:
        session.add(NetworkRecord(id=NETWORK_ID, attribution=attribution))
    elif attribution not in network.attribution.splitlines():
        network.attribution += f"\n{attribution}"
    session.flush()
    geometry = route.geometry.model_dump(mode="json")
    existing_route = session.get(RouteRecord, route.id)
    direction_id = route.properties.direction_id
    direction = session.get(DirectionRecord, direction_id)
    if existing_route is not None or direction is not None:
        sequence = list(session.scalars(select(RouteStopRecord.stop_id)
                        .where(RouteStopRecord.direction_id == direction_id).order_by(RouteStopRecord.sequence)))
        if (existing_route is None or existing_route.network_id != NETWORK_ID
                or existing_route.provenance != "verified" or existing_route.name != route.properties.name
                or direction is None or direction.route_id != route.id or direction.geometry != geometry
                or sequence != stop_ids):
            raise ValueError("ID маршрута или направления уже связан с другими данными")
    else:
        session.add(RouteRecord(id=route.id, name=route.properties.name, network_id=NETWORK_ID, provenance="verified"))
        session.flush()
        session.add(DirectionRecord(id=direction_id, route_id=route.id, geometry=geometry))
    for stop in stops.values():
        lon, lat = stop.geometry.coordinates
        old = session.get(StopRecord, stop.id)
        if old is None:
            session.add(StopRecord(
                id=stop.id, network_id=NETWORK_ID, name=stop.properties.name,
                longitude=lon, latitude=lat, provenance="verified",
            ))
        elif (old.network_id, old.name, old.longitude, old.latitude, old.provenance) != (
            NETWORK_ID, stop.properties.name, lon, lat, "verified",
        ):
            raise ValueError(f"ID остановки уже связан с другими данными: {stop.id}")
    session.flush()
    if direction is None:
        session.add_all(RouteStopRecord(direction_id=direction_id, sequence=index, stop_id=stop_id)
                        for index, stop_id in enumerate(stop_ids))
    if scenario is not None:
        scenario.config = ScenarioConfig.model_validate({**scenario.config, "route_id": route.id}).model_dump()
        scenario.route_id = route.id


def main() -> None:
    parser = argparse.ArgumentParser(description="Импорт GeoJSON направления и остановок")
    parser.add_argument("geojson", type=Path)
    parser.add_argument("--scenario", help="ID существующего сценария для привязки к направлению")
    args = parser.parse_args()
    try:
        corridor = Corridor.model_validate_json(args.geojson.read_bytes())
        with SessionLocal.begin() as session:
            import_corridor(session, corridor, args.scenario)
    except ValidationError as exc:
        fields = ", ".join(".".join(map(str, error["loc"])) for error in exc.errors())
        parser.exit(2, f"Некорректный GeoJSON. Поля: {fields}\n")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Ошибка импорта: {exc}\n")


if __name__ == "__main__":
    main()
