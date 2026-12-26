package kg.bishkek.transport;

import java.util.*;

import static kg.bishkek.transport.Json.get;
import static kg.bishkek.transport.Observations.Measurement;

final class RoutePriorityScorer {
    private static final int FRESH_SECONDS = 900;
    private static final int HISTORY_SECONDS = 1800;
    private static final double HIGH_LOAD = 0.90;

    record Priority(int censoredTrips, Double maxLoadRatio, Double headwayRatio, List<String> evidenceIds) {
        double score() {
            // A censored trip outweighs the combined contribution of occupancy and headway.
            return 4 * censoredTrips + Math.min(1, Objects.requireNonNullElse(maxLoadRatio, 0.0))
                    + Math.min(2, Objects.requireNonNullElse(headwayRatio, 0.0));
        }

        boolean sustained() { return !evidenceIds.isEmpty(); }
        boolean needsVehicle() { return sustained() || (headwayRatio != null && headwayRatio > 1); }
    }

    private RoutePriorityScorer() {}

    static Priority score(int now, int capacity, List<Measurement> measurements, String terminal,
                          List<Map<String, Object>> vehicles, Integer measuredHeadway, Double targetHeadway) {
        var byStop = new TreeMap<String, LinkedHashMap<String, Measurement>>();
        for (var item : measurements) {
            if (item.second() <= now - HISTORY_SECONDS || item.second() > now || terminal.equals(item.stop())) continue;
            var trips = byStop.computeIfAbsent(item.stop(), key -> new LinkedHashMap<>());
            trips.putLast(item.trip(), item);
        }
        int censoredTrips = 0;
        var evidence = new LinkedHashSet<String>();
        for (var trips : byStop.values()) {
            var rows = new ArrayList<>(trips.values());
            if (rows.getLast().second() <= now - FRESH_SECONDS) continue;
            int streak = 0;
            var high = new ArrayList<String>();
            for (var row : rows.reversed()) {
                if (row.conflict()) break;
                if (row.censored() && high.size() == streak) streak++;
                if (row.load() == null || row.load() / capacity < HIGH_LOAD) break;
                high.add(row.trip());
            }
            censoredTrips = Math.max(censoredTrips, streak);
            if (high.size() >= 2) evidence.addAll(high);
        }
        Double load = vehicles.stream().filter(v -> v.get("trip_id") != null)
                .map(v -> {
                    Number value = get(Json.<Map<String, Object>>get(v, "load"), "value");
                    return value == null ? null : value.doubleValue() / ((Number) v.get("capacity")).intValue();
                }).filter(Objects::nonNull).max(Double::compare).orElse(null);
        return new Priority(censoredTrips, load, measuredHeadway == null || targetHeadway == null || targetHeadway <= 0
                ? null : measuredHeadway / targetHeadway, List.copyOf(evidence));
    }
}
