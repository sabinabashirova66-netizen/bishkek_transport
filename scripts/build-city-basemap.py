"""Extract the local Bishkek map from a Geofabrik Kyrgyzstan .osm.pbf file."""

import argparse
import json
from pathlib import Path

import osmium


BOUNDS = (74.46, 42.83, 74.78, 43.00)
ROADS = {
    "motorway", "trunk", "primary", "secondary", "tertiary",
    "residential", "unclassified", "living_street", "service",
}


class Basemap(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.features = []

    def way(self, way):
        tags = way.tags
        road = tags.get("highway")
        if road in ROADS:
            kind = "road"
        elif tags.get("waterway") in {"river", "canal"}:
            kind = "waterway"
        elif tags.get("railway") == "rail":
            kind = "rail"
        elif way.is_closed() and tags.get("natural") == "water":
            kind = "water"
        elif way.is_closed() and tags.get("leisure") == "park":
            kind = "park"
        else:
            return

        coordinates = [(round(node.lon, 6), round(node.lat, 6)) for node in way.nodes if node.location.valid()]
        if len(coordinates) < 2:
            return
        west, south, east, north = BOUNDS
        longitudes, latitudes = zip(*coordinates)
        if max(longitudes) < west or min(longitudes) > east or max(latitudes) < south or min(latitudes) > north:
            return
        area = kind in {"park", "water"}
        if area and (len(coordinates) < 4 or coordinates[0] != coordinates[-1]):
            return
        self.features.append({
            "type": "Feature",
            "properties": {
                "osm_id": way.id, "kind": kind,
                "highway": road if kind == "road" else None,
                "name": tags.get("name:ru") or tags.get("name"),
            },
            "geometry": {
                "type": "Polygon" if area else "LineString",
                "coordinates": [coordinates] if area else coordinates,
            },
        })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("extract", type=Path)
    args = parser.parse_args()
    reader = osmium.io.Reader(str(args.extract))
    timestamp = reader.header().get("osmosis_replication_timestamp")
    reader.close()
    basemap = Basemap()
    basemap.apply_file(str(args.extract), locations=True)
    if not basemap.features:
        raise SystemExit("No features found in the Bishkek bounds")
    result = {
        "type": "FeatureCollection",
        "metadata": {
            "source": "OpenStreetMap contributors via Geofabrik",
            "source_url": "https://download.geofabrik.de/asia/kyrgyzstan.html",
            "timestamp": timestamp,
            "license": "ODbL 1.0",
            "bbox": BOUNDS,
        },
        "features": basemap.features,
    }
    output = Path(__file__).resolve().parents[1] / "apps/web/public/data/map/bishkek.geojson"
    output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"{len(basemap.features)} features written to {output}")


if __name__ == "__main__":
    main()
