"""Read the network and scenario catalog into the public v1 DTOs."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.models import (
    ApprovedTurnbackRecord, DirectionRecord, NetworkRecord, RoadSegmentRecord,
    RouteRecord, RouteStopRecord, ScenarioRecord, StopRecord,
)
from apps.api.scenario_config import ScenarioConfig
from apps.api.schemas import Network, Position, Route, RouteStop, Scenario, ScenarioCatalog, Stop

NETWORK_ID = "akzhar-provisional-v1"


def read_network(session: Session) -> Network:
    network = session.get(NetworkRecord, NETWORK_ID)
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
         "properties": {"provenance": segment.provenance, "constraints": segment.constraints}}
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


def read_scenarios(session: Session) -> ScenarioCatalog:
    items = []
    for record in session.scalars(
        select(ScenarioRecord).join(RouteRecord).where(RouteRecord.network_id == NETWORK_ID)
        .order_by(ScenarioRecord.id)
    ):
        config = ScenarioConfig.model_validate(record.config)
        if config.route_id != record.route_id:
            raise ValueError(f"Маршрут сценария {record.id} расходится с его конфигурацией")
        items.append(Scenario(
            id=record.id, title=record.title, description=record.description,
            route_id=config.route_id, config_version=config.version,
            illustrative=True, parameter_labels=config.parameter_labels(),
        ))
    return ScenarioCatalog(items=items)
