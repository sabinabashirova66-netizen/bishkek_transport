package kg.bishkek.transport;

import java.util.*;

import static kg.bishkek.transport.Json.*;

final class PeakEtaCalculator {
    private static final int DEFAULT_DWELL_SECONDS = 5;

    private PeakEtaCalculator() {}

    static int etaToStopSeconds(Simulation line, int fromStopIndex, int targetStopIndex) {
        if (line == null || targetStopIndex <= fromStopIndex) return 0;
        int start = Math.max(0, fromStopIndex);
        int end = Math.min(line.stops.size() - 1, targetStopIndex);
        if (end <= start) return 0;
        int[] traffic = line.currentTraffic();
        int legSeconds = line.legSeconds();
        int total = 0;
        for (int leg = start; leg < end; leg++) {
            total += legSeconds + (leg < traffic.length ? traffic[leg] : 0);
            total += estimatedDwellSeconds(line, leg);
        }
        return total;
    }

    static boolean arrivesBeforePeakEnd(int nowSecond, int etaSeconds, Integer peakEndSecond) {
        return peakEndSecond == null || (long) nowSecond + etaSeconds < peakEndSecond;
    }

    private static int estimatedDwellSeconds(Simulation line, int stopIndex) {
        String stopId = line.stops.get(stopIndex).id();
        var latest = line.observations.latestStop.get(stopId);
        if (latest == null) return DEFAULT_DWELL_SECONDS;
        Map<String, Object> boardings = get(latest.dto(), "boardings");
        Map<String, Object> alightings = get(latest.dto(), "alightings");
        Object boardValue = boardings == null ? null : boardings.get("value");
        Object alightValue = alightings == null ? null : alightings.get("value");
        if (boardValue instanceof Number b && alightValue instanceof Number a) {
            return DEFAULT_DWELL_SECONDS + 2 * b.intValue() + a.intValue();
        }
        return DEFAULT_DWELL_SECONDS;
    }
}
