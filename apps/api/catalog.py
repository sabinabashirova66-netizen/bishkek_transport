"""Read the network and scenario catalog into the public v1 DTOs."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.models import (
    ApprovedTurnbackRecord, DirectionRecord, NetworkRecord, RoadSegmentRecord,
    RouteRecord, RouteStopRecord, ScenarioRecord, StopRecord,
)
from apps.api.recommender import OperatingLimits
from apps.api.scenario_config import ScenarioConfig
from apps.api.schemas import Network, Position, Route, RouteStop, Scenario, ScenarioCatalog, Stop

NETWORK_ID = "akzhar-provisional-v1"
MAP_NETWORK_ID = "b2-osm-2026-12-05"


def read_network(session: Session, network_id: str | None = None) -> Network:
    if network_id is None:
        network = session.get(NetworkRecord, MAP_NETWORK_ID) or session.get(NetworkRecord, NETWORK_ID)
    else:
        network = session.get(NetworkRecord, network_id)
    if network is None:
        return Network(version="unavailable", stops=[], routes=[], approved_turnbacks=[],
                       attribution="Каталог сети не загружен.")

    stops = session.scalars(
        select(StopRecord).where(StopRecord.network_id == network.id).order_by(StopRecord.id)
    )
    directions = session.execute(
        select(RouteRecord, DirectionRecord).join(DirectionRecord)
        .where(RouteRecord.network_id == network.id).order_by(RouteRecord.id, DirectionRecord.id)
    )
    sequences: dict[str, list[RouteStop]] = {}
    for link in session.scalars(
        select(RouteStopRecord).join(DirectionRecord).join(RouteRecord)
        .where(RouteRecord.network_id == network.id)
        .order_by(RouteStopRecord.direction_id, RouteStopRecord.sequence)
    ):
        sequences.setdefault(link.direction_id, []).append(
            RouteStop(stop_id=link.stop_id, sequence=link.sequence)
        )
    segments = [
        {"type": "Feature", "id": segment.id, "geometry": segment.geometry,
         "properties": (segment.constraints if network.id == MAP_NETWORK_ID else
                        {"provenance": segment.provenance, "constraints": segment.constraints})}
        for segment in session.scalars(
            select(RoadSegmentRecord).where(RoadSegmentRecord.network_id == network.id)
            .order_by(RoadSegmentRecord.id)
        )
    ]
    turnbacks = session.scalars(
        select(ApprovedTurnbackRecord.stop_id).join(DirectionRecord).join(RouteRecord)
        .where(RouteRecord.network_id == network.id).distinct().order_by(ApprovedTurnbackRecord.stop_id)
    )
    return Network(
        version=network.id,
        attribution=network.attribution,
        stops=[
            Stop.model_validate(
                {"id": stop.id, "name": stop.name, "provenance": stop.provenance,
                 "position": Position(longitude=stop.longitude, latitude=stop.latitude)}
            )
            for stop in stops
        ],
        routes=[
            Route.model_validate(
                {"id": route.id, "name": route.name, "direction_id": direction.id,
                 "geometry": direction.geometry, "provenance": route.provenance,
                 "stop_sequence": sequences.get(direction.id, [])}
            )
            for route, direction in directions
        ],
        road_segments={"type": "FeatureCollection", "features": segments} if segments else None,
        approved_turnbacks=list(turnbacks),
    )


def operating_limits(session: Session, route: Route, config: ScenarioConfig) -> OperatingLimits:
    stops = tuple(stop.stop_id for stop in route.stop_sequence)
    turnbacks = []
    geometry = route.geometry or {}
    coordinates = geometry.get("coordinates")
    if (route.provenance == "verified" and geometry.get("type") == "LineString"
            and isinstance(coordinates, list) and len(coordinates) >= 2
            and all(isinstance(point, list) and len(point) >= 2
                    and type(point[0]) in (float, int) and -180 <= point[0] <= 180
                    and type(point[1]) in (float, int) and -90 <= point[1] <= 90 for point in coordinates)):
        for turn in session.scalars(select(ApprovedTurnbackRecord)
                                    .where(ApprovedTurnbackRecord.direction_id == route.direction_id)
                                    .order_by(ApprovedTurnbackRecord.stop_id)):
            seconds = turn.constraints.get("reserve_return_seconds")
            if type(seconds) is int and seconds > 0 and turn.constraints.get("geometry_verified") is True:
                turnbacks.append((turn.stop_id, seconds))
    # These locations are permitted only in the illustrative simulation.
    hold_stops = frozenset({
        "akzhar-ibraimova-provisional": ("stop-intermediate-provisional",),
        "direction-akzhar-to-ibraimova": ("stop-akzhar-3rd-street",),
        "route-31u-training-outbound": ("stop-akzhar-3rd-street", "stop-elebesova-north"),
        "route-32u-training-outbound": ("stop-fere", "stop-shkolnaya"),
    }.get(route.direction_id, ())) if route.provenance == "scenario" else frozenset()
    return OperatingLimits(
        stops, config.capacity, config.cycle_minutes, config.planning_load_ratio, hold_stops, tuple(turnbacks),
    )


def read_scenarios(session: Session) -> ScenarioCatalog:
    network_id = MAP_NETWORK_ID if session.get(NetworkRecord, MAP_NETWORK_ID) else NETWORK_ID
    items = []
    for record in session.scalars(
        select(ScenarioRecord).join(RouteRecord).where(RouteRecord.network_id == network_id)
        .order_by(ScenarioRecord.id)
    ):
        config = ScenarioConfig.model_validate(record.config)
        if config.route_id != record.route_id:
            raise ValueError(f"Маршрут сценария {record.id} расходится с его конфигурацией")
        items.append(Scenario(
            id=record.id, title=record.title, description=record.description,
            route_id=config.route_id, config_version=config.version,
            illustrative=True, parameter_labels=config.parameter_labels(), defaults=config,
        ))
    return ScenarioCatalog(items=items)
