package kg.bishkek.transport;

import org.junit.jupiter.api.Test;

import java.math.BigInteger;
import java.util.*;

import static kg.bishkek.transport.Json.*;
import static org.junit.jupiter.api.Assertions.*;

class SmartSimulationTest {
    private static final String RUN = "00000000-0000-0000-0000-000000000099";

    @Test
    void legacyConfigManifestRemainsUnchangedAndSmartFieldsValidate() {
        var legacy = obj("status", "illustrative", "version", "a1-v1", "route_id", "route-31-provisional",
                "capacity", 70, "demand_passengers_per_hour", 400, "cycle_minutes", 84,
                "active_vehicles", 7, "reserve_vehicles", 1, "planning_load_ratio", 0.85);
        var withDefaults = ScenarioInputs.defaults(legacy);
        assertTrue(withDefaults.containsKey("peak_end_second"));
        assertNull(withDefaults.get("peak_end_second"));
        assertNull(withDefaults.get("cabin_wave_drop_ratio"));
        var manifest = ScenarioInputs.manifest(withDefaults);
        assertFalse(manifest.containsKey("peak_end_second"));
        assertFalse(manifest.containsKey("cabin_wave_drop_ratio"));

        var validSmart = new LinkedHashMap<>(legacy);
        validSmart.put("peak_end_second", 3600);
        validSmart.put("cabin_wave_drop_ratio", 0.35);
        validSmart.put("transfer", obj("destination_route_id", "route-32u-training", "stop_id", "stop-vitebskaya",
                "minimum_source_vehicles", 2, "destination_vehicles", 2, "destination_cycle_minutes", 16,
                "destination_demand", 480, "max_donor_headway_seconds", 300, "max_donor_load_ratio", 0.75,
                "return_after_normal_trips", 2, "return_on_donor_overload", true, "destination_reserve_vehicles", 0));
        assertDoesNotThrow(() -> ScenarioInputs.validate(validSmart));

        for (var invalid : List.of(
                obj("peak_end_second", 0),
                obj("peak_end_second", 7201),
                obj("cabin_wave_drop_ratio", 0.0),
                obj("cabin_wave_drop_ratio", 1.1),
                obj("transfer", obj("max_donor_headway_seconds", 0)),
                obj("transfer", obj("max_donor_load_ratio", 1.5)),
                obj("transfer", obj("return_after_normal_trips", 0)),
                obj("transfer", obj("return_on_donor_overload", "yes")),
                obj("transfer", obj("destination_reserve_vehicles", -1))
        )) {
            var broken = new LinkedHashMap<>(legacy);
            broken.putAll(invalid);
            assertThrows(ApiException.class, () -> ScenarioInputs.validate(broken));
        }
    }

    @Test
    void cabinWaveSuppressesReserveOnlyWithoutUpstreamOverload() {
        var stops = List.of("s0", "s1", "market", "end");
        var cleanWave = simWithConfig(obj("cabin_wave_drop_ratio", 0.35, "reserve_vehicles", 1, "active_vehicles", 2),
                stops, 1);
        cleanWave.second = 900;
        addMeasurement(cleanWave, 700, "s0", "t1", 15.0, false);
        addMeasurement(cleanWave, 760, "s1", "t1", 35.0, true);
        addMeasurement(cleanWave, 820, "market", "t1", 10.0, false);
        addMeasurement(cleanWave, 800, "s0", "t2", 18.0, false);
        addMeasurement(cleanWave, 850, "s1", "t2", 35.0, true);
        addMeasurement(cleanWave, 890, "market", "t2", 12.0, false);

        assertTrue(CabinWaveAnalyzer.isTransientWave(cleanWave, "s1"));
        var cleanReserve = option(Recommender.options(RUN, cleanWave, List.of(), List.of()), "DISPATCH_RESERVE");
        assertEquals("unavailable", cleanReserve.dto().get("status"));
        assertNull(cleanReserve.command());
        assertTrue(String.valueOf(cleanReserve.dto().get("unavailable_reason")).contains("Волна салона"));

        var upstreamOverload = simWithConfig(obj("cabin_wave_drop_ratio", 0.35, "reserve_vehicles", 1, "active_vehicles", 2),
                stops, 1);
        upstreamOverload.second = 900;
        addMeasurement(upstreamOverload, 700, "s0", "t1", 32.0, false); // >= 0.90 * 35 = 31.5
        addMeasurement(upstreamOverload, 760, "s1", "t1", 35.0, true);
        addMeasurement(upstreamOverload, 820, "market", "t1", 10.0, false);
        addMeasurement(upstreamOverload, 800, "s0", "t2", 20.0, false);
        addMeasurement(upstreamOverload, 850, "s1", "t2", 35.0, true);
        addMeasurement(upstreamOverload, 890, "market", "t2", 10.0, false);

        assertFalse(CabinWaveAnalyzer.isTransientWave(upstreamOverload, "s1"));
        var keptReserve = option(Recommender.options(RUN, upstreamOverload, List.of(), List.of()), "DISPATCH_RESERVE");
        assertEquals("available", keptReserve.dto().get("status"));
        assertNotNull(keptReserve.command());

        var disabled = simWithConfig(obj("reserve_vehicles", 1, "active_vehicles", 2), stops, 1);
        disabled.second = 900;
        addMeasurement(disabled, 760, "s1", "t1", 35.0, true);
        addMeasurement(disabled, 820, "market", "t1", 10.0, false);
        assertFalse(CabinWaveAnalyzer.isTransientWave(disabled, "s1"));
    }

    @Test
    void peakEtaCalculatorRejectsLateReserveDispatch() {
        var stops = List.of("s0", "s1", "s2", "end");
        var line = simWithConfig(obj("cycle_minutes", 12, "traffic_jitter_seconds", 0, "alternating_delay_seconds", 0,
                "reserve_vehicles", 1, "active_vehicles", 2, "peak_end_second", 1050), stops, 1);
        line.second = 900;
        // legSeconds = 720 / (2 * 3) = 120s per leg, default dwell = 5s -> 2 legs = 250s -> 900 + 250 = 1150 >= 1050
        int eta = PeakEtaCalculator.etaToStopSeconds(line, 0, 2);
        assertEquals(250, eta);
        assertFalse(PeakEtaCalculator.arrivesBeforePeakEnd(900, eta, 1050));
        assertTrue(PeakEtaCalculator.arrivesBeforePeakEnd(900, eta, 1200));
        assertTrue(PeakEtaCalculator.arrivesBeforePeakEnd(900, eta, null));

        addMeasurement(line, 760, "s2", "t1", 35.0, true);
        addMeasurement(line, 860, "s2", "t2", 35.0, true);
        var lateReserve = option(Recommender.options(RUN, line, List.of(), List.of()), "DISPATCH_RESERVE");
        assertEquals("unavailable", lateReserve.dto().get("status"));
        assertNull(lateReserve.command());
        assertTrue(String.valueOf(lateReserve.dto().get("unavailable_reason")).contains("спада пика"));

        var inTime = simWithConfig(obj("cycle_minutes", 12, "traffic_jitter_seconds", 0, "alternating_delay_seconds", 0,
                "reserve_vehicles", 1, "active_vehicles", 2, "peak_end_second", 1300), stops, 1);
        inTime.second = 900;
        addMeasurement(inTime, 760, "s2", "t1", 35.0, true);
        addMeasurement(inTime, 860, "s2", "t2", 35.0, true);
        var okReserve = option(Recommender.options(RUN, inTime, List.of(), List.of()), "DISPATCH_RESERVE");
        assertEquals("available", okReserve.dto().get("status"));
        assertNotNull(okReserve.command());
    }

    @Test
    void transferRulesProtectDonorByHeadwayLoadAndCapacityRisk() {
        var stops = List.of("first", "middle", "transfer");
        var donor = simWithConfig(obj("route_id", "31u", "cycle_minutes", 12, "active_vehicles", 3,
                "reserve_vehicles", 0, "traffic_jitter_seconds", 0), stops, 1);
        donor.advanceTo(10);
        var bus = donor.bus("bus-01");
        assertNotNull(bus);

        // 3 buses -> 2 left -> headway = 720 / 2 = 360s
        var strictHeadway = obj("minimum_source_vehicles", 1, "max_donor_headway_seconds", 300);
        assertTrue(TransferRules.donorBlock(donor, bus, bus.trip, strictHeadway).contains("интервал"));

        var looseHeadway = obj("minimum_source_vehicles", 1, "max_donor_headway_seconds", 400);
        assertNull(TransferRules.donorBlock(donor, bus, bus.trip, looseHeadway));

        // Load > max_donor_load_ratio
        addMeasurement(donor, 10, "first", bus.trip, 28.0, false); // 28 / 35 = 0.80
        var strictLoad = obj("minimum_source_vehicles", 1, "max_donor_load_ratio", 0.75);
        assertTrue(TransferRules.donorBlock(donor, bus, bus.trip, strictLoad).contains("загрузка"));

        // Active CAPACITY_RISK alert on donor
        var busyDonor = simWithConfig(obj("route_id", "31u", "cycle_minutes", 6, "active_vehicles", 3,
                "reserve_vehicles", 0, "capacity", 4, "traffic_jitter_seconds", 0), stops, 2500);
        busyDonor.advanceTo(260);
        var busyBus = busyDonor.buses.stream().filter(b -> !b.removed && b.trip != null).findFirst().orElseThrow();
        assertTrue(TransferRules.hasCapacityRisk(busyDonor));
        assertTrue(TransferRules.donorBlock(busyDonor, busyBus, busyBus.trip,
                obj("minimum_source_vehicles", 1)).contains("CAPACITY_RISK"));
    }

    @Test
    void transferredBusAutoReturnsAfterConsecutiveNormalTrips() {
        var transferCfg = obj("destination_route_id", "32u", "stop_id", "transfer", "minimum_source_vehicles", 1,
                "destination_vehicles", 2, "destination_cycle_minutes", 6, "destination_demand", 1,
                "return_after_normal_trips", 2);
        var source = simWithConfig(obj("route_id", "31u", "cycle_minutes", 6, "active_vehicles", 3,
                "reserve_vehicles", 0, "traffic_jitter_seconds", 0, "transfer", transferCfg),
                List.of("first", "middle", "transfer"), 1);
        var destination = simWithConfig(obj("route_id", "32u", "cycle_minutes", 6, "active_vehicles", 2,
                "reserve_vehicles", 0, "traffic_jitter_seconds", 0),
                List.of("transfer", "other", "last"), 1);

        advanceLines(source, destination, 10);
        var bus = source.bus("bus-01");
        assertNotNull(bus);
        assertTrue(source.schedule(new Simulation.Command("TRANSFER", bus.id, "transfer", bus.trip, 0, "31u", "32u"),
                (sec, ok) -> {}, false, destination, 1));

        // Wait for forward transfer to arrive on destination
        advanceLines(source, destination, 210);
        var moved = destination.bus("bus-01");
        assertNotNull(moved);
        assertEquals("31u", moved.originRoute);
        assertEquals(2, source.active());
        assertEquals(3, destination.active());

        // Advance through 2 normal trips on destination -> bus auto-returns to source
        advanceLines(source, destination, 1200);
        assertNull(destination.bus("bus-01"));
        var returned = source.bus("bus-01");
        assertNotNull(returned);
        assertNull(returned.originRoute);
        assertEquals(0, returned.normalTripsAfterTransfer);
        assertEquals(3, source.active());
        assertEquals(2, destination.active());
    }

    @Test
    void transferredBusAutoReturnsWhenDonorOverloads() {
        var transferCfg = obj("destination_route_id", "32u", "stop_id", "transfer", "minimum_source_vehicles", 1,
                "destination_vehicles", 2, "destination_cycle_minutes", 6, "destination_demand", 1,
                "return_on_donor_overload", true);
        var source = simWithConfig(obj("route_id", "31u", "cycle_minutes", 6, "active_vehicles", 3,
                "reserve_vehicles", 0, "capacity", 35, "traffic_jitter_seconds", 0, "transfer", transferCfg),
                List.of("first", "middle", "transfer"), 1);
        var destination = simWithConfig(obj("route_id", "32u", "cycle_minutes", 6, "active_vehicles", 2,
                "reserve_vehicles", 0, "capacity", 35, "traffic_jitter_seconds", 0),
                List.of("transfer", "other", "last"), 1);

        advanceLines(source, destination, 10);
        var bus = source.bus("bus-01");
        assertNotNull(bus);
        assertTrue(source.schedule(new Simulation.Command("TRANSFER", bus.id, "transfer", bus.trip, 0, "31u", "32u"),
                (sec, ok) -> {}, false, destination, 1));
        advanceLines(source, destination, 350);
        assertNotNull(destination.bus("bus-01"));
        assertEquals("31u", destination.bus("bus-01").originRoute);

        // Simulate donor overload observed publicly before bus-01 finishes its trip on destination
        addMeasurement(source, source.second, "first", "donor-overload-trip", 34.0, false);
        assertTrue(TransferRules.hasDonorOverload(source));

        // After finishing its current trip on destination, bus returns to source
        advanceLines(source, destination, 450);
        assertNull(destination.bus("bus-01"));
        assertNotNull(source.bus("bus-01"));
        assertNull(source.bus("bus-01").originRoute);
    }

    @Test
    void scheduleReturnTransferMovesBusBackManuallyWithCallback() {
        var source = simWithConfig(obj("route_id", "31u", "cycle_minutes", 6, "active_vehicles", 3,
                "reserve_vehicles", 0, "traffic_jitter_seconds", 0),
                List.of("first", "middle", "transfer"), 1);
        var destination = simWithConfig(obj("route_id", "32u", "cycle_minutes", 6, "active_vehicles", 2,
                "reserve_vehicles", 0, "traffic_jitter_seconds", 0),
                List.of("transfer", "other", "last"), 1);

        advanceLines(source, destination, 10);
        var bus = source.bus("bus-01");
        assertNotNull(bus);
        assertTrue(source.schedule(new Simulation.Command("TRANSFER", bus.id, "transfer", bus.trip, 0, "31u", "32u"),
                (sec, ok) -> {}, false, destination, 1));
        advanceLines(source, destination, 210);

        var moved = destination.bus("bus-01");
        assertNotNull(moved);
        assertEquals("31u", moved.originRoute);
        assertFalse(destination.scheduleReturnTransfer(destination.bus("bus-32-01"), source, (s, ok) -> {}));

        var callbacks = new ArrayList<Boolean>();
        assertTrue(destination.scheduleReturnTransfer(moved, source, (sec, ok) -> callbacks.add(ok)));
        advanceLines(source, destination, 450);

        assertEquals(List.of(true), callbacks);
        assertNull(destination.bus("bus-01"));
        var back = source.bus("bus-01");
        assertNotNull(back);
        assertNull(back.originRoute);
        assertEquals(3, source.active());
        assertEquals(2, destination.active());
    }

    private static Recommender.Option option(List<Recommender.Option> options, String kind) {
        return options.stream().filter(o -> kind.equals(o.dto().get("kind"))).findFirst().orElseThrow();
    }

    private static void addMeasurement(Simulation line, int second, String stop, String trip, double load, boolean censored) {
        var dto = obj("stop_id", stop, "trip_id", trip,
                "boardings", Observations.data(0, "passengers", "test", time(second), censored),
                "alightings", Observations.data(0, "passengers", "test", time(second), false),
                "load_after", Observations.data(load, "passengers", "test", time(second), false));
        var m = new Observations.Measurement(second, stop, "bus-test", trip, load, 4.0, censored, false, dto);
        line.observations.measurements.add(m);
        line.observations.fullRoute.add(m);
        line.observations.latestStop.put(stop, m);
    }

    private static void advanceLines(Simulation source, Simulation destination, int target) {
        while (source.second < target) {
            int boundary = Math.min(target, Math.min(source.nextEvent(), destination.nextEvent()));
            source.advanceTo(boundary);
            destination.advanceTo(boundary);
        }
    }

    private static Simulation simWithConfig(Map<String, Object> extra, List<String> stops, int demand) {
        var base = obj("status", "illustrative", "version", "smart-test", "route_id", "31u",
                "capacity", 35, "demand_passengers_per_hour", demand, "cycle_minutes", 6,
                "active_vehicles", 3, "reserve_vehicles", 0, "planning_load_ratio", 0.85,
                "traffic_jitter_seconds", 0);
        base.putAll(extra);
        var config = ScenarioInputs.defaults(base);
        var inputs = obj("direction_id", config.get("route_id"), "geometry", null, "stops",
                java.util.stream.IntStream.range(0, stops.size())
                        .mapToObj(i -> List.of(stops.get(i), 74.0 + i * 0.01, 42.8)).toList());
        String prefix = "32u".equals(config.get("route_id")) ? "bus-32" : "bus";
        return new Simulation(config, ScenarioInputs.manifest(config), inputs, BigInteger.valueOf(42),
                prefix, (at, kind, payload) -> {});
    }
}
