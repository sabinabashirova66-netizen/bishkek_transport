"""Install the B2 corridor and the interactive A7 scenarios."""

from dataclasses import dataclass
import json
from pathlib import Path

from sqlalchemy.orm import Session

from apps.api.catalog import MAP_NETWORK_ID
from apps.api.database import SessionLocal
from apps.api.models import (
    DirectionRecord, NetworkRecord, RoadSegmentRecord, RouteRecord, RouteStopRecord,
    ScenarioRecord, StopRecord,
)
from apps.api.route_geometry import RouteGeometry
from apps.api.scenario_config import ScenarioConfig, TransferConfig
from apps.api.schemas import Network
from apps.api.seed import insert_once, seed

MAP_FILE = Path(__file__).resolve().parents[2] / "data/map/network.json"
DESCRIPTION = "Учебная симуляция на геометрии OpenStreetMap. Параметры движения и спроса условны."


@dataclass(frozen=True)
class ScenarioPreset:
    id: str
    title: str
    demand: int
    delay: int = 0
    reserve: int = 1
    door_counter_failure: bool = False


PRESETS = (
    ScenarioPreset("a7-headway", "Учебный коридор · сбой интервалов", 110, delay=135),
    ScenarioPreset("a7-overload", "Учебный коридор · устойчивый перегруз", 1150),
    ScenarioPreset("a7-overload-no-reserve", "Учебный коридор · перегруз без резерва", 1150, reserve=0),
    ScenarioPreset("a7-sensor-failure", "Учебный коридор · отказ счётчиков", 1150, door_counter_failure=True),
)


def install_corridor(session: Session, network: Network) -> None:
    if network.version != MAP_NETWORK_ID or network.approved_turnbacks:
        raise ValueError("Unexpected corridor version or unverified turnback")
    stops = {stop.id: stop for stop in network.stops}
    if len(stops) != len(network.stops) or len(network.routes) != 1:
        raise ValueError("Expected one corridor with unique stop identifiers")
    route = network.routes[0]
    sequence = sorted(route.stop_sequence, key=lambda link: link.sequence)
    if [link.sequence for link in sequence] != list(range(1, len(sequence) + 1)):
        raise ValueError("Expected continuous one-based corridor stop sequence")
    if len(sequence) < 3 or len({link.stop_id for link in sequence}) != len(sequence):
        raise ValueError("Expected at least three distinct corridor stops")
    if not route.geometry or route.geometry.get("type") != "LineString":
        raise ValueError("Expected corridor LineString")
    RouteGeometry(
        [tuple(point) for point in route.geometry["coordinates"]],
        [(stops[link.stop_id].position.longitude, stops[link.stop_id].position.latitude) for link in sequence],
    )

    insert_once(session, NetworkRecord, id=network.version, attribution=network.attribution)
    for stop in stops.values():
        insert_once(
            session, StopRecord, id=stop.id, network_id=network.version, name=stop.name,
            longitude=stop.position.longitude, latitude=stop.position.latitude, provenance=stop.provenance,
        )
    insert_once(
        session, RouteRecord, id=route.id, network_id=network.version, name=route.name,
        provenance=route.provenance,
    )
    insert_once(session, DirectionRecord, id=route.direction_id, route_id=route.id, geometry=route.geometry)
    for link in sequence:
        insert_once(
            session, RouteStopRecord, direction_id=route.direction_id,
            sequence=link.sequence, stop_id=link.stop_id,
        )
    for feature in (network.road_segments or {}).get("features", []):
        insert_once(
            session, RoadSegmentRecord, id=feature["id"], network_id=network.version,
            geometry=feature["geometry"], provenance="verified", constraints=feature["properties"],
        )
    for preset in PRESETS:
        config = ScenarioConfig(
            status="illustrative", version="a7-v1", route_id=route.id, capacity=35,
            demand_passengers_per_hour=preset.demand, cycle_minutes=48, active_vehicles=12,
            reserve_vehicles=preset.reserve, planning_load_ratio=0.85, traffic_jitter_seconds=0,
            alternating_delay_seconds=preset.delay, door_counter_failure=preset.door_counter_failure,
            observation_mode="sensor_failure" if preset.door_counter_failure else "door",
        )
        insert_once(
            session, ScenarioRecord, id=preset.id, title=preset.title, description=DESCRIPTION,
            route_id=route.id, config=config.model_dump(),
        )


def install_transfer_training(session: Session, network: Network) -> None:
    """Split the study corridor into two simulated lines sharing a terminal."""
    corridor = network.routes[0]
    point = "stop-vitebskaya"
    split = next(i for i, link in enumerate(corridor.stop_sequence) if link.stop_id == point)
    features = json.loads(MAP_FILE.with_name("stops.geojson").read_text())["features"]
    vertex = next(row["properties"]["route_vertex"] for row in features if row["properties"]["id"] == point)
    assert corridor.geometry is not None
    coordinates = corridor.geometry["coordinates"]
    source, destination = "route-31u-training", "route-32u-training"
    for route_id, name, links, path in (
        (source, "31У", corridor.stop_sequence[:split + 1], coordinates[:vertex + 1]),
        (destination, "32У", corridor.stop_sequence[split:], coordinates[vertex:]),
    ):
        direction_id = f"{route_id}-outbound"
        insert_once(session, RouteRecord, id=route_id, network_id=network.version, name=name, provenance="scenario")
        insert_once(session, DirectionRecord, id=direction_id, route_id=route_id,
                    geometry={"type": "LineString", "coordinates": path})
        for index, link in enumerate(links, 1):
            insert_once(session, RouteStopRecord, direction_id=direction_id, sequence=index, stop_id=link.stop_id)

    for scenario_id, title, stop in (
        ("dispatch-transfer", "Две линии · перевод на Витебской", point),
        ("dispatch-no-transfer-point", "Две линии · точка перехода не согласована", None),
    ):
        config = ScenarioConfig(
            status="illustrative", version="dispatch-v1", route_id=source,
            capacity=35, demand_passengers_per_hour=110, cycle_minutes=12, active_vehicles=3,
            reserve_vehicles=0, planning_load_ratio=0.85, traffic_jitter_seconds=0,
            transfer=TransferConfig(destination_route_id=destination, stop_id=stop, minimum_source_vehicles=2,
                                    destination_vehicles=2, destination_cycle_minutes=16, destination_demand=480),
        )
        insert_once(session, ScenarioRecord, id=scenario_id, title=title, description=DESCRIPTION,
                    route_id=source, config=config.model_dump())


def main() -> None:
    network = Network.model_validate_json(MAP_FILE.read_bytes())
    seed()
    with SessionLocal.begin() as session:
        install_corridor(session, network)
        install_transfer_training(session, network)


if __name__ == "__main__":
    main()
