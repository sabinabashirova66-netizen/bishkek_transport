package kg.bishkek.transport;

import org.junit.jupiter.api.Test;

import java.math.BigInteger;
import java.util.*;

import static kg.bishkek.transport.Json.*;
import static org.junit.jupiter.api.Assertions.*;

class SimulationTest {
    @Test
    void generatorMatchesPythonStringSeedAndIntegerRejection() {
        var demand = new PythonRandom("demand:42");
        assertEquals(0.18911632396335198, demand.nextDouble());
        assertEquals(0.6205187418428088, demand.nextDouble());
        assertEquals(0.1585710687219335, demand.nextDouble());
        var traffic = new PythonRandom("traffic:42");
        assertEquals(List.of(75, 71, 84, 88, 5, 3, 12, 33, 8, 45),
                java.util.stream.IntStream.range(0, 10).mapToObj(i -> traffic.below(91)).toList());
    }

    @Test
    void connectedLinesMoveBusOnlyAfterTerminalAndRunEventsShareAClock() {
        var events = new ArrayList<Map<String, Object>>();
        Observations.EventSink sink = (at, kind, body) -> events.add(obj("at", at, "kind", kind, "payload", body));
        var source = line("source", "bus", 3, List.of("first", "holding", "transfer"), sink);
        var destination = line("destination", "bus-32", 2, List.of("transfer", "middle", "last"), sink);
        advanceLines(source, destination, 10);
        var bus = source.bus("bus-01");
        var transfer = new Simulation.Command("TRANSFER", bus.id, "transfer", bus.trip, 0, "source", "destination");
        assertTrue(source.schedule(transfer, (second, applied) ->
                events.add(obj("at", second, "kind", "EXECUTED", "applied", applied)), false, destination, 2));
        advanceLines(source, destination, 121);
        assertEquals("На исходной линии должно остаться не менее 2 автобусов.",
                source.transferBlock(source.bus("bus-02"), source.bus("bus-02").trip, 2));
        assertEquals(3, source.active());
        assertEquals(2, destination.active());
        advanceLines(source, destination, 195);
        assertEquals(2, source.active());
        assertEquals(3, destination.active());
        assertNull(source.bus(bus.id));
        assertEquals("bus-01-trip-2", destination.bus(bus.id).trip);
        assertEquals(180.0, source.targetHeadway());
        assertEquals(120.0, destination.targetHeadway());
        var kinds = events.stream().map(event -> event.get("kind")).toList();
        int applied = kinds.indexOf("EXECUTED");
        assertTrue(applied >= 0);
        assertEquals(List.of("EXECUTED", "GPS", "ALIGHT", "BOARD"), kinds.subList(applied, applied + 4));
        assertEquals(events.get(applied).get("at"), events.get(applied + 1).get("at"));
    }

    @Test
    void manualHoldFinishesAtDepartureAfterNormalDwellAndExtraPause() {
        var line = line("source", "bus", 3, List.of("first", "holding", "last"), (at, kind, payload) -> {});
        line.advanceTo(10);
        var bus = line.bus("bus-01");
        int arrival = bus.arrival;
        var executed = new ArrayList<Integer>();
        assertTrue(line.schedule(new Simulation.Command("HOLD", bus.id, "holding", bus.trip, 60, "source", null),
                (at, applied) -> { assertTrue(applied); executed.add(at); }, true, null, 0));
        line.advanceTo(arrival);
        assertTrue(bus.holdActive);
        assertTrue(executed.isEmpty());
        assertTrue(bus.departure - arrival >= 65);
        int departure = bus.departure;
        line.advanceTo(departure);
        assertEquals(List.of(departure), executed);
        assertFalse(bus.holdActive);
    }

    private static void advanceLines(Simulation source, Simulation destination, int target) {
        while (source.second < target) {
            int boundary = Math.min(target, Math.min(source.nextEvent(), destination.nextEvent()));
            source.advanceTo(boundary);
            destination.advanceTo(boundary);
        }
    }

    private static Simulation line(String route, String prefix, int fleet, List<String> stops, Observations.EventSink sink) {
        var config = ScenarioInputs.defaults(obj("route_id", route, "capacity", 35, "demand_passengers_per_hour", 1,
                "cycle_minutes", 6, "active_vehicles", fleet, "reserve_vehicles", 0, "traffic_jitter_seconds", 0));
        var inputs = obj("direction_id", route, "geometry", null, "stops",
                java.util.stream.IntStream.range(0, stops.size())
                        .mapToObj(index -> List.of(stops.get(index), 74.0 + index * 0.01, 42.8)).toList());
        return new Simulation(config, ScenarioInputs.manifest(config), inputs, BigInteger.valueOf(42), prefix, sink);
    }
}
