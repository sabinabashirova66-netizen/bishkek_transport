package kg.bishkek.transport;

import org.junit.jupiter.api.Test;

import java.util.*;

import static kg.bishkek.transport.Json.*;
import static org.junit.jupiter.api.Assertions.*;

class MultiLineRecommenderTest {
    private static final String RUN = "00000000-0000-0000-0000-000000000042";

    @Test
    void recommendsTransferWithBothHeadwaysAfterRepeatedOverload() {
        var donor = line("31u", 3, List.of(measurement(110, "low", 20, false)), 20, 95);
        var target = line("32u", 2, List.of(measurement(100, "first", 34, false),
                measurement(220, "second", 35, true)), 35, 155);
        var option = MultiLineRecommender.transfer(RUN, 250, donor, target, "shared", checks(null, null)).orElseThrow();
        assertEquals("available", option.dto().get("status"));
        assertEquals("TRANSFER", option.command().kind());
        assertEquals("31u-bus", option.command().vehicle());
        assertEquals("32u", option.command().destination());
        assertEquals("shared", option.command().stop());
        var forecast = Json.<Map<String, Object>>get(option.dto(), "forecast");
        assertEquals(3.0, Json.<Map<String, Object>>get(forecast, "source_headway_minutes").get("value"));
        assertEquals(2.0, Json.<Map<String, Object>>get(forecast, "destination_headway_minutes").get("value"));
        assertEquals(List.of("second", "first"), option.dto().get("evidence_ids"));
    }

    @Test
    void protectsDonorAndRejectsTransfersThatMissThePeak() {
        var donor = line("31u", 3, List.of(), 20, 95);
        var target = line("32u", 2, List.of(measurement(100, "first", 35, true),
                measurement(220, "second", 35, true)), 35, 155);
        for (var failure : List.of(checks("Защита донора", null), checks(null, "Спад пика"))) {
            var option = MultiLineRecommender.transfer(RUN, 250, donor, target, "shared", failure).orElseThrow();
            assertEquals("unavailable", option.dto().get("status"));
            assertEquals(failure.donorBlock("", "") == null ? failure.peakBlock("") : failure.donorBlock("", ""),
                    option.dto().get("unavailable_reason"));
            assertNull(option.command());
        }
        assertEquals("unavailable", MultiLineRecommender.transfer(RUN, 250, donor, target, null, checks(null, null))
                .orElseThrow().dto().get("status"));
    }

    @Test
    void ranksSimultaneousDeficitsUsingTripStreakLoadAndHeadway() {
        var first = measurement(100, "first", 35, true);
        var second = measurement(220, "second", 35, true);
        var donor = line("31u", 3, List.of(first, second), 35, 170);
        var target = line("32u", 2, List.of(first, measurement(220, "second", 34, false)), 34, 370);
        assertEquals(2, donor.priority().censoredTrips());
        assertEquals(0, target.priority().censoredTrips());
        assertTrue(donor.priority().score() > target.priority().score());
        assertTrue(line("32u", 2, List.of(first), 35, 190).priority().score()
                > line("32u", 2, List.of(first), 34, 180).priority().score());
        assertEquals("unavailable", MultiLineRecommender.transfer(RUN, 250, donor, target, "shared", checks(null, null))
                .orElseThrow().dto().get("status"));
        var oneTrip = line("32u", 2, List.of(first, measurement(220, "first", 35, true)), 35, 190);
        assertTrue(MultiLineRecommender.transfer(RUN, 250, donor, oneTrip, "shared", checks(null, null)).isEmpty());
    }

    @Test
    void advancesAcceptedTransferToDestinationAndKeepsLegacyRunsOptIn() {
        var legacy = runInputs(null, null);
        legacy.advance(420);
        assertTrue(legacy.recommendations().stream().noneMatch(item -> "TRANSFER".equals(item.get("kind"))));
        assertFalse(legacy.vehicles().getFirst().containsKey("origin_route_id"));

        var run = runInputs(1600, null);
        run.advance(420);
        var recommendation = recommendation(run, "TRANSFER");
        assertEquals("available", recommendation.get("status"));
        var body = obj("recommendation_id", recommendation.get("id"), "choice", "accept", "actor", "dispatcher", "reason", null);
        var decision = run.decide("auto-transfer", body);
        assertEquals("pending", decision.get("execution_status"));
        assertEquals(decision, run.decide("auto-transfer", body));
        var command = run.dispatch.commands().getFirst();
        String vehicle = get(command, "vehicle_id");
        assertEquals("32u", command.get("destination_route_id"));
        assertNotNull(run.dispatch.acknowledge(get(decision, "id"), vehicle).get("acknowledged_at"));

        run.advance(400);
        var moved = run.vehicles().stream().filter(v -> vehicle.equals(v.get("vehicle_id"))).findFirst().orElseThrow();
        assertEquals("32u", moved.get("route_id"));
        assertEquals("31u", moved.get("origin_route_id"));
        assertEquals("applied", run.dispatch.commands().getFirst().get("execution_status"));
    }

    @Test
    void selectsAndDeploysTheReadyReserveOnTheReceivingLine() {
        var run = runInputs(null, 1);
        run.advance(420);
        var transfer = recommendation(run, "TRANSFER");
        assertEquals("На принимающей линии есть готовый резерв.", transfer.get("unavailable_reason"));
        var reserve = recommendation(run, "DISPATCH_RESERVE");
        assertEquals("available", reserve.get("status"));
        var decision = run.decide("reserve", obj("recommendation_id", reserve.get("id"), "choice", "accept",
                "actor", "dispatcher", "reason", null));
        assertEquals("pending", decision.get("execution_status"));
        run.advance(1);
        assertTrue(run.vehicles().stream().anyMatch(v -> "bus-32-03".equals(v.get("vehicle_id"))
                && "32u".equals(v.get("route_id")) && v.get("trip_id") != null));
    }

    @Test
    void rejectsTransferWhenTheRuntimeEtaMissesThePeak() {
        var run = runInputs(410, null);
        run.advance(420);
        var transfer = recommendation(run, "TRANSFER");
        assertEquals("Автобус не успеет до спада пика.", transfer.get("unavailable_reason"));
    }

    @Test
    void manualReturnTransferMovesBusBackToOriginAndClearsOriginRoute() {
        var run = runInputs(1600, null);
        run.advance(420);
        var transfer = recommendation(run, "TRANSFER");
        var decision = run.decide("auto-transfer", obj("recommendation_id", transfer.get("id"), "choice", "accept",
                "actor", "dispatcher", "reason", null));
        String vehicle = get(run.dispatch.commands().getFirst(), "vehicle_id");
        assertNotNull(run.dispatch.acknowledge(get(decision, "id"), vehicle).get("acknowledged_at"));

        Map<String, Object> moved = null;
        for (int elapsed = 0; elapsed < 600; elapsed += 60) {
            run.advance(60);
            var candidate = run.vehicles().stream().filter(v -> vehicle.equals(v.get("vehicle_id"))).findFirst().orElseThrow();
            if ("32u".equals(candidate.get("route_id")) && candidate.get("trip_id") != null) {
                moved = candidate;
                break;
            }
        }
        assertNotNull(moved);
        assertEquals("32u", moved.get("route_id"));
        assertEquals("31u", moved.get("origin_route_id"));
        var snapshot = run.snapshot();
        var availability = Json.<List<Map<String, Object>>>get(snapshot, "command_availability").stream()
                .filter(item -> vehicle.equals(item.get("vehicle_id"))).findFirst().orElseThrow();
        assertNull(availability.get("return_reason"));

        var returnDecision = run.send(obj("kind", "RETURN_TRANSFER", "vehicle_id", vehicle,
                "trip_id", moved.get("trip_id"), "stop_id", "shared"));
        assertEquals("pending", returnDecision.get("execution_status"));
        var returnCommand = run.dispatch.commands().getFirst();
        assertEquals("RETURN_TRANSFER", returnCommand.get("kind"));
        assertEquals("32u", returnCommand.get("source_route_id"));
        assertEquals("31u", returnCommand.get("destination_route_id"));
        assertNotNull(run.dispatch.acknowledge(get(returnDecision, "id"), vehicle).get("acknowledged_at"));

        run.advance(400);
        var returned = run.vehicles().stream().filter(v -> vehicle.equals(v.get("vehicle_id"))).findFirst().orElseThrow();
        assertEquals("31u", returned.get("route_id"));
        assertFalse(returned.containsKey("origin_route_id"));
        assertEquals("applied", run.dispatch.commands().getFirst().get("execution_status"));
    }

    private static Map<String, Object> recommendation(LiveRun run, String kind) {
        return run.recommendations().stream().filter(item -> kind.equals(item.get("kind"))).findFirst().orElseThrow();
    }

    private static LiveRun runInputs(Integer peak, Integer reserve) {
        var config = obj("route_id", "31u", "capacity", 4, "demand_passengers_per_hour", 1, "cycle_minutes", 6,
                "active_vehicles", 3, "reserve_vehicles", 0, "planning_load_ratio", 0.85, "traffic_jitter_seconds", 0,
                "peak_end_second", peak, "transfer", obj("destination_route_id", "32u", "stop_id", "shared",
                        "minimum_source_vehicles", 2, "destination_vehicles", 2, "destination_cycle_minutes", 6,
                        "destination_demand", 2000, "destination_reserve_vehicles", reserve));
        var inputs = obj("config", config, "direction_id", "31u", "geometry", null, "hold_stops", List.of(),
                "turnbacks", List.of(), "stops", stops("first", "middle", "shared"), "overrides", Map.of(),
                "input_hash", "test", "operations", List.of(), "destination", obj("direction_id", "32u", "geometry", null,
                        "stops", stops("shared", "other", "last"), "hold_stops", List.of()));
        return new LiveRun(obj("id", RUN, "seed", 42, "parameters", inputs, "run_mode", "manual", "policy", "FIXED"));
    }

    private static List<List<?>> stops(String first, String middle, String last) {
        return List.of(List.of(first, 74.0, 42.8), List.of(middle, 74.01, 42.8), List.of(last, 74.02, 42.8));
    }

    private static MultiLineRecommender.Checks checks(String donor, String peak) {
        return new MultiLineRecommender.Checks() {
            @Override public String donorBlock(String vehicle, String trip) { return donor; }
            @Override public String peakBlock(String vehicle) { return peak; }
        };
    }

    private static MultiLineRecommender.Line line(String route, int deployed, List<Observations.Measurement> measurements,
                                                  int load, int headway) {
        var vehicles = List.of(obj("vehicle_id", route + "-bus", "trip_id", route + "-trip", "capacity", 35,
                "load", obj("value", load)));
        return new MultiLineRecommender.Line(route, 360, deployed, vehicles, List.of(),
                RoutePriorityScorer.score(250, 35, measurements, "last", vehicles, headway, 360.0 / deployed));
    }

    private static Observations.Measurement measurement(int second, String trip, double load, boolean censored) {
        return new Observations.Measurement(second, "first-stop", "bus", trip, load, null, censored, false, Map.of());
    }
}
