package kg.bishkek.transport;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.util.*;

import static kg.bishkek.transport.Json.*;

@Component
class Catalog {
    static final String MAP = "b2-osm-2026-12-05";
    private final JdbcTemplate jdbc;

    Catalog(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    List<Map<String, Object>> rows(String sql, Object... args) {
        return jdbc.queryForList(sql, args).stream().map(row -> {
            var converted = new LinkedHashMap<String, Object>();
            row.forEach((name, value) -> converted.put(name, dbValue(value)));
            return (Map<String, Object>) converted;
        }).toList();
    }

    Map<String, Object> row(String sql, Object... args) {
        return rows(sql, args).stream().findFirst().orElse(null);
    }

    int update(String sql, Object... args) {
        return jdbc.update(sql, args);
    }

    void batch(String sql, List<Object[]> args) {
        if (!args.isEmpty()) jdbc.batchUpdate(sql, args);
    }

    String networkId() {
        var record = row("select id from networks where id in (?, ?) order by id desc limit 1",
                MAP, "akzhar-provisional-v1");
        return record == null ? null : get(record, "id");
    }

    Map<String, Object> network() {
        String id = networkId();
        if (id == null) return obj("version", "unavailable", "stops", List.of(), "routes", List.of(), "road_segments", null,
                "approved_turnbacks", List.of(), "attribution", "Каталог сети не загружен.");
        var network = row("select attribution from networks where id=?", id);
        var stops = rows("select id,name,provenance,longitude,latitude from stops where network_id=? order by id", id)
                .stream().map(stop -> obj("id", stop.get("id"), "name", stop.get("name"), "provenance",
                        stop.get("provenance"), "position", obj("longitude", stop.get("longitude"),
                        "latitude", stop.get("latitude")))).toList();
        var routes = rows("""
                select r.id,r.name,r.provenance,d.id direction_id,d.geometry
                from routes r join directions d on d.route_id=r.id
                where r.network_id=? order by r.id,d.id
                """, id);
        for (var route : routes) {
            route.put("stop_sequence", rows("select stop_id,sequence from route_stops where direction_id=? order by sequence",
                    route.get("direction_id")));
        }
        var segments = rows("select id, geometry, provenance, constraints from road_segments where network_id=? order by id", id)
                .stream().map(segment -> obj("type", "Feature", "id", segment.get("id"), "geometry", segment.get("geometry"),
                        "properties", MAP.equals(id) ? segment.get("constraints") : obj("provenance", segment.get("provenance"),
                        "constraints", segment.get("constraints")))).toList();
        var turns = rows("""
                select distinct a.stop_id from approved_turnbacks a join directions d on d.id=a.direction_id
                join routes r on r.id=d.route_id where r.network_id=? order by a.stop_id
                """, id).stream().map(turn -> turn.get("stop_id")).toList();
        return obj("version", id, "stops", stops, "routes", routes, "approved_turnbacks", turns, "attribution",
                network.get("attribution"), "road_segments", segments.isEmpty() ? null : obj("type", "FeatureCollection",
                        "features", segments));
    }

    Map<String, Object> scenarios() {
        return obj("items", rows("""
                select s.id,s.title,s.description,s.route_id,s.config from scenarios s
                join routes r on r.id=s.route_id where r.network_id=? order by s.id
                """, networkId()).stream().map(record -> {
            var config = ScenarioInputs.defaults(get(record, "config"));
            return obj("defaults", config, "id", record.get("id"), "title", record.get("title"), "description",
                    record.get("description"), "route_id", record.get("route_id"), "time_zone", "Asia/Bishkek",
                    "config_version", config.get("version"), "illustrative", true, "parameter_labels", ScenarioInputs.LABELS);
        }).toList());
    }

    Map<String, Object> runInputs(String scenario, Map<String, Object> overrides) {
        var preset = row("select config from scenarios where id=?", scenario);
        if (preset == null) throw new ApiException(404, "Сценарий не найден");
        var config = ScenarioInputs.apply(get(preset, "config"), overrides);
        var inputs = lineInputs(get(config, "route_id"), false);
        inputs.put("config", ScenarioInputs.manifest(config));
        var transfer = Json.<Map<String, Object>>get(config, "transfer");
        if (transfer != null) {
            if (config.get("route_id").equals(transfer.get("destination_route_id"))) {
                throw new ApiException(409, "Для сценария не загружена принимающая линия.");
            }
            var destination = lineInputs(get(transfer, "destination_route_id"), true);
            destination.remove("turnbacks");
            inputs.put("destination", destination);
        }
        String hash = sha256(sorted(inputs));
        inputs.put("input_hash", hash);
        inputs.put("overrides", overrides);
        inputs.put("operations", List.of());
        return inputs;
    }

    private Map<String, Object> lineInputs(String id, boolean destination) {
        var route = row("""
                select r.provenance,d.id direction_id,d.geometry from routes r
                join directions d on d.route_id=r.id where r.id=? order by d.id limit 1
                """, id);
        if (route == null) throw noLine(destination);
        String direction = get(route, "direction_id");
        var stops = rows("""
                select s.id, s.longitude, s.latitude from stops s join route_stops rs on rs.stop_id=s.id
                where rs.direction_id=? order by rs.sequence
                """, direction).stream().map(stop -> List.of(stop.get("id"), stop.get("longitude"), stop.get("latitude"))).toList();
        if (stops.size() < 2) throw noLine(destination);
        String provenance = get(route, "provenance");
        List<String> holds = !"scenario".equals(provenance) ? List.of() : switch (direction) {
            case "akzhar-ibraimova-provisional" -> List.of("stop-intermediate-provisional");
            case "direction-akzhar-to-ibraimova" -> List.of("stop-akzhar-3rd-street");
            case "route-31u-training-outbound" -> List.of("stop-akzhar-3rd-street", "stop-elebesova-north");
            case "route-32u-training-outbound" -> List.of("stop-fere", "stop-shkolnaya");
            default -> List.of();
        };
        var turnbacks = new ArrayList<List<Object>>();
        if ("verified".equals(provenance) && route.get("geometry") != null) {
            for (var turn : rows("select stop_id,constraints from approved_turnbacks where direction_id=? order by stop_id", direction)) {
                var rules = Json.<Map<String, Object>>get(turn, "constraints");
                if (Boolean.TRUE.equals(rules.get("geometry_verified"))
                        && rules.get("reserve_return_seconds") instanceof Integer duration && duration > 0) {
                    turnbacks.add(List.of(turn.get("stop_id"), duration));
                }
            }
        }
        return obj("direction_id", direction, "geometry", route.get("geometry"), "stops", stops,
                "hold_stops", holds, "turnbacks", turnbacks);
    }

    private ApiException noLine(boolean destination) {
        return new ApiException(409, destination ? "Для сценария не загружена принимающая линия."
                : "Для сценария не загружены остановки направления");
    }
}
