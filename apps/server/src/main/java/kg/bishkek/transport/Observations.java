package kg.bishkek.transport;

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.util.*;

import static kg.bishkek.transport.Json.*;

final class Observations {
    interface EventSink { void event(int second, String kind, Map<String, Object> payload); }
    record Interval(int start, int end, int boardings) {}
    record Measurement(int second, String stop, String vehicle, String trip, Double load, Double headway,
                       boolean censored, boolean conflict, Map<String, Object> dto) {}

    private final Simulation line;
    private final String direction;
    private final EventSink sink;
    final List<Measurement> measurements = new ArrayList<>();
    final List<Measurement> fullRoute = new ArrayList<>();
    final Map<String, Measurement> latestStop = new LinkedHashMap<>();
    private final Map<String, Measurement> latestTrip = new HashMap<>();
    private final Map<String, List<Interval>> intervals = new HashMap<>();
    private final Map<String, Deque<String>> fullStreak = new TreeMap<>();
    private final Map<String, Integer> censoredAt = new HashMap<>();

    Observations(Simulation line, String direction, EventSink sink) {
        this.line = line;
        this.direction = direction;
        this.sink = sink;
    }

    void observe(Simulation.Bus bus, boolean start, boolean terminal, List<Simulation.Passenger> boarding,
                 List<Simulation.Passenger> leaving) {
        int second = line.second;
        String at = time(second);
        var location = line.stops.get(bus.stop);
        String stop = location.id();
        var context = obj("vehicle_id", bus.id, "trip_id", bus.trip, "stop_id", stop);
        sink.event(second, "GPS", obj("vehicle_id", bus.id, "trip_id", bus.trip, "longitude",
                location.longitude(), "latitude", location.latitude(), "source", "simulated_GPS"));

        String mode = get(line.config, "observation_mode");
        boolean doors = !Boolean.TRUE.equals(line.config.get("door_counter_failure")) && !mode.equals("sensor_failure");
        Integer entries = doors ? boarding.size() : null;
        Integer exits = doors ? leaving.size() : null;
        Integer fareEntries = null;
        Integer fareExits = null;
        String source = "simulated_door_counters";
        String coverage = "complete";
        String agreement = "not_checked";
        String reason = null;
        boolean override = false;
        if (mode.equals("sensor_failure")) {
            override = true;
            source = "none";
            coverage = "unavailable";
            reason = "Оба источника недоступны";
        } else if (mode.startsWith("fare_")) {
            override = true;
            boolean partial = mode.equals("fare_partial");
            fareEntries = fareCount(boarding, "ENTRY");
            fareExits = fareCount(leaving, "EXIT");
            if (partial && doors) {
                source = "door_counters";
                agreement = "consistent";
            } else {
                source = "fare";
                coverage = partial ? "partial" : "complete";
                reason = partial ? "Неполные регистрации без счётчиков" : null;
                entries = partial ? null : fareEntries;
                exits = partial ? null : fareExits;
            }
        }

        var pastTrip = latestTrip.get(bus.trip);
        Double before = start ? Double.valueOf(0) : pastTrip == null ? null : pastTrip.load();
        Double load = before != null && entries != null && exits != null ? before - exits + entries : null;
        boolean censored = !terminal && load != null && load == line.capacity;
        if (!override && load == null) {
            coverage = "unavailable";
            reason = "Нет достоверного баланса дверных счётчиков";
        }
        String primary = override ? source : load == null ? "none" : "door_counters";
        String observed = override && !source.equals("door_counters") ? at : null;
        String counterSource = observed == null ? "door_counters" : source;
        var board = data(entries, "passengers", counterSource, entries != null ? at : observed, censored);
        var alight = data(exits, "passengers", counterSource, exits != null ? at : observed, false);
        var loadValue = data(load, "passengers", observed == null ? "derived_from_counters" : source,
                load != null ? at : observed, false);
        if (coverage.equals("partial")) {
            board.put("lower", fareEntries);
            alight.put("lower", fareExits);
        }

        var previous = bus.shortTurn == null ? latestStop.get(stop) : null;
        Double headway = previous != null && previous.second() < second ? (second - previous.second()) / 60.0 : null;
        var headwayValue = data(headway, "minutes", "GPS", at, false);
        var dto = obj("observation", obj("primary_source", primary, "coverage", coverage, "agreement", agreement,
                        "fare_entries", fareEntries, "fare_exits", fareExits, "reason", reason),
                "vehicle_id", bus.id, "trip_id", bus.trip, "stop_id", stop, "arrival_at", at,
                "boardings", board, "alightings", alight, "load_after", loadValue, "headway_minutes", headwayValue);
        var measurement = new Measurement(second, stop, bus.id, bus.trip, load, headway, censored, false, dto);
        measurements.add(measurement);
        latestTrip.put(bus.trip, measurement);
        if (bus.shortTurn == null) {
            fullRoute.add(measurement);
            latestStop.put(stop, measurement);
            if (!terminal) updateDemand(measurement, previous, entries);
        }
        if (override) {
            context.put("coverage", coverage);
            context.put("agreement", agreement);
        }
        counterEvent(second, "ALIGHT", context, exits, source);
        counterEvent(second, "BOARD", context, entries, source);
        if (fareEntries != null && fareExits != null) {
            context.put("coverage", source.equals("door_counters") ? "partial" : coverage);
            counterEvent(second, "EXIT", context, fareExits, "fare");
            counterEvent(second, "ENTRY", context, fareEntries, "fare");
        }
    }

    private void counterEvent(int at, String kind, Map<String, Object> context, Integer count, String source) {
        var payload = new LinkedHashMap<>(context);
        payload.put("count", count);
        payload.put("source", source);
        sink.event(at, kind, payload);
    }

    private int fareCount(List<Simulation.Passenger> passengers, String kind) {
        double missRate = number(line.config, "fare_miss_rate");
        if (missRate == 0) return passengers.size();
        int total = 0;
        for (var passenger : passengers) {
            var key = "fare:" + line.seed + ":" + passenger.index() + ":" + kind;
            byte[] hash = digest("SHA-256", key.getBytes(StandardCharsets.UTF_8));
            double draw = new BigInteger(1, Arrays.copyOf(hash, 8)).doubleValue();
            if (draw >= missRate * 0x1.0p64) total++;
        }
        return total;
    }

    private void updateDemand(Measurement item, Measurement previous, Integer entries) {
        var streak = fullStreak.computeIfAbsent(item.stop(), key -> new ArrayDeque<>());
        if (item.censored()) {
            if (streak.size() == 2) streak.removeFirst();
            streak.addLast(item.trip());
            censoredAt.put(item.stop(), item.second());
        } else {
            streak.clear();
        }
        if (previous != null && item.headway() != null && entries != null && item.load() != null
                && !item.censored() && previous.load() != null && !previous.censored()) {
            intervals.computeIfAbsent(item.stop(), key -> new ArrayList<>())
                    .add(new Interval(previous.second(), item.second(), entries));
        }
    }

    List<Map<String, Object>> demand() {
        int now = line.second;
        int start = now / 900 * 900;
        var results = new ArrayList<Map<String, Object>>();
        for (int i = 0; i < line.stops.size() - 1; i++) {
            String stop = line.stops.get(i).id();
            var rates = intervals.getOrDefault(stop, List.of()).stream()
                    .filter(interval -> interval.start() >= start && interval.end() <= now)
                    .map(interval -> 3600.0 * interval.boardings() / (interval.end() - interval.start()))
                    .sorted().toList();
            var latest = latestStop.get(stop);
            boolean incomplete = latest != null && (latest.load() == null || latest.conflict());
            String source = "uncensored_boarding_rate_median";
            var value = data(null, "passengers/hour", source, null,
                    !incomplete && censoredAt.getOrDefault(stop, -1) >= start);
            if (!incomplete && rates.size() >= 3) {
                value.put("value", median(rates));
                value.put("lower", rates.getFirst());
                value.put("upper", rates.getLast());
                value.put("status", "estimated");
                value.put("confidence", "low");
                value.put("observed_at", time(now));
            }
            String basis = incomplete ? "Свежий замер неполный или противоречивый."
                    : rates.size() >= 3 ? "Медиана темпов посадки в сопоставимых окнах; границы по выборке."
                    : "Меньше трёх интервалов с полной посадкой.";
            results.add(obj("stop_id", stop, "direction_id", direction, "window_start", time(start),
                    "window_end", time(start + 900), "passengers_per_hour", value, "sample_count", rates.size(),
                    "basis", basis));
        }
        return results;
    }

    List<Map<String, Object>> alerts() {
        var result = new ArrayList<Map<String, Object>>();
        fullStreak.forEach((stop, trips) -> {
            if (!trips.isEmpty() && line.second - latestStop.get(stop).second() < 900) {
                String message = trips.size() == 2
                        ? "Два последовательных заполненных рейса; возможен необслуженный спрос."
                        : "Автобус заполнен; возможен необслуженный спрос.";
                result.add(obj("id", "a3-capacity-" + stop + "-" + trips.getLast(), "kind", "CAPACITY_RISK",
                        "severity", "warning", "message", message, "stop_id", stop, "evidence_ids", List.copyOf(trips)));
            }
        });
        return result;
    }

    Map<String, Object> vehicle(Simulation.Bus bus, boolean terminal, boolean multiLine) {
        var position = line.position(bus);
        var latest = latestTrip.get(bus.trip);
        boolean stopped = bus.trip != null && line.second < bus.departure;
        Integer departure = !terminal && stopped && bus.next >= 0 ? bus.departure - line.second : null;
        return obj("vehicle_id", bus.id, "trip_id", bus.trip, "position", position, "position_quality",
                position == null ? "insufficient_data" : "high", "load", latest == null
                        ? data(null, "passengers", null, null, false) : latest.dto().get("load_after"),
                "capacity", line.capacity, "next_stop_id", bus.next >= 0 && bus.trip != null
                        ? line.stops.get(bus.next).id() : null, "stopped_at_id",
                stopped ? line.stops.get(bus.stop).id() : null, "departure_seconds", departure,
                "hold_departure_seconds", bus.holdActive ? departure : null, "route_id", multiLine ? line.route : null);
    }

    String quality(List<Map<String, Object>> vehicles) {
        var recent = measurements.stream().filter(item -> line.second - item.second() < 900).toList();
        if ((!recent.isEmpty() && recent.stream().noneMatch(item -> item.load() != null))
                || recent.stream().anyMatch(Measurement::conflict)) return "low";
        int checks = 0;
        int valid = 0;
        for (var vehicle : vehicles) {
            if (vehicle.get("trip_id") == null) continue;
            checks += 2;
            if (vehicle.get("position") != null) valid++;
            if (Json.<Map<String, Object>>get(vehicle, "load").get("value") != null) valid++;
        }
        for (var item : recent) {
            checks += 2;
            if (item.load() != null) valid++;
            if (item.headway() != null) valid++;
        }
        if (valid == 0) return "insufficient_data";
        if (checks == valid) return "high";
        return valid * 2 >= checks ? "medium" : "low";
    }

    static Map<String, Object> data(Number value, String unit, String source, String at, boolean censored) {
        return obj("value", value, "unit", unit, "status", value == null ? "unavailable" : "measured",
                "confidence", value == null ? "insufficient_data" : "high", "source", source, "observed_at", at,
                "lower", null, "upper", null, "censored", censored);
    }

    static double median(List<Double> sorted) {
        int mid = sorted.size() / 2;
        return sorted.size() % 2 == 0 ? (sorted.get(mid - 1) + sorted.get(mid)) / 2 : sorted.get(mid);
    }
}
