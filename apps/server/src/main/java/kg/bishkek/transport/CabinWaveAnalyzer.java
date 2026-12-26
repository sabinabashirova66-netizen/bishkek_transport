package kg.bishkek.transport;

import java.util.*;

import static kg.bishkek.transport.Observations.Measurement;

final class CabinWaveAnalyzer {
    private static final int HISTORY_SECONDS = 1800;
    private static final int FRESH_SECONDS = 900;
    private static final double HIGH_LOAD_RATIO = 0.90;
    private static final double EPSILON = 1e-9;

    private CabinWaveAnalyzer() {}

    static boolean isTransientWave(Simulation line, String stopId) {
        if (line == null || stopId == null) return false;
        Object rawRatio = line.config.get("cabin_wave_drop_ratio");
        if (!(rawRatio instanceof Number ratio)) return false;
        List<String> stops = line.stops.stream().map(Simulation.Stop::id).toList();
        return isTransientWave(stops, line.capacity, line.second, ratio.doubleValue(),
                line.observations.fullRoute, stopId);
    }

    static boolean isTransientWave(List<String> stops, int capacity, int nowSecond, Double dropRatio,
                                   List<Measurement> measurements, String stopId) {
        if (dropRatio == null || !Double.isFinite(dropRatio) || dropRatio <= 0 || capacity <= 0
                || stops == null || stopId == null || measurements == null) {
            return false;
        }
        int stopIndex = stops.indexOf(stopId);
        if (stopIndex < 0 || stopIndex >= stops.size() - 1) return false;
        String nextStopId = stops.get(stopIndex + 1);
        Set<String> upstreamStops = new HashSet<>(stops.subList(0, stopIndex));

        var atStopByTrip = new LinkedHashMap<String, Measurement>();
        var atNextByTrip = new LinkedHashMap<String, Measurement>();
        for (var item : measurements) {
            if (item.second() <= nowSecond - HISTORY_SECONDS || item.second() > nowSecond) continue;
            if (item.conflict()) continue;
            if (upstreamStops.contains(item.stop())) {
                if (item.censored() || (item.load() != null && item.load() + EPSILON >= HIGH_LOAD_RATIO * capacity)) {
                    return false;
                }
            } else if (stopId.equals(item.stop()) && item.load() != null) {
                atStopByTrip.put(item.trip(), item);
            } else if (nextStopId.equals(item.stop()) && item.load() != null) {
                atNextByTrip.put(item.trip(), item);
            }
        }

        var pairs = new ArrayList<Map.Entry<Measurement, Measurement>>();
        for (var entry : atStopByTrip.entrySet()) {
            Measurement next = atNextByTrip.get(entry.getKey());
            if (next != null && next.second() >= entry.getValue().second()) {
                pairs.add(Map.entry(entry.getValue(), next));
            }
        }
        if (pairs.isEmpty()) return false;
        pairs.sort(Comparator.comparingInt(pair -> pair.getValue().second()));
        if (pairs.getLast().getValue().second() <= nowSecond - FRESH_SECONDS) return false;

        double requiredDrop = dropRatio * capacity;
        int start = Math.max(0, pairs.size() - 2);
        for (int i = start; i < pairs.size(); i++) {
            var pair = pairs.get(i);
            double drop = pair.getKey().load() - pair.getValue().load();
            if (drop + EPSILON < requiredDrop) return false;
        }
        return true;
    }
}
