package kg.bishkek.transport;

import java.util.*;

import static kg.bishkek.transport.Json.*;

final class TransferRules {
    private static final int FRESH_SECONDS = 900;
    private static final double OVERLOAD_RATIO = 0.90;
    private static final double EPSILON = 1e-9;

    private TransferRules() {}

    static String donorBlock(Simulation donor, Simulation.Bus bus, String trip, Map<String, Object> transferConfig) {
        if (donor == null) return "Нет подходящего автобуса на рейсе исходной линии.";
        int minimum = transferConfig != null && transferConfig.get("minimum_source_vehicles") instanceof Number n
                ? n.intValue() : 1;
        String base = donor.baseTransferBlock(bus, trip, minimum);
        if (base != null) return base;
        if (transferConfig == null) return null;

        if (transferConfig.get("max_donor_headway_seconds") instanceof Number maxHeadway) {
            int remaining = donor.deployed() - donor.pendingTransfers() - 1;
            if (remaining <= 0 || (double) donor.cycle / remaining > maxHeadway.doubleValue()) {
                return "Защита донора: интервал исходной линии после перевода превысит допустимый.";
            }
        }
        if (transferConfig.get("max_donor_load_ratio") instanceof Number maxLoad) {
            Double loadRatio = currentDonorLoadRatio(donor);
            if (loadRatio != null && loadRatio > maxLoad.doubleValue()) {
                return "Защита донора: загрузка исходной линии превысила допустимую.";
            }
        }
        if (hasCapacityRisk(donor)) {
            return "Защита донора: на исходной линии зафиксирован риск нехватки мест (CAPACITY_RISK).";
        }
        return null;
    }

    static boolean hasDonorOverload(Simulation donor) {
        if (donor == null) return false;
        if (hasCapacityRisk(donor)) return true;
        Double loadRatio = currentDonorLoadRatio(donor);
        return loadRatio != null && loadRatio + EPSILON >= OVERLOAD_RATIO;
    }

    static boolean hasCapacityRisk(Simulation donor) {
        return donor.observations.alerts().stream().anyMatch(alert -> "CAPACITY_RISK".equals(alert.get("kind")));
    }

    static Double currentDonorLoadRatio(Simulation donor) {
        if (donor == null || donor.capacity <= 0) return null;
        Double maxRatio = null;
        for (Simulation.Bus candidate : donor.buses) {
            if (candidate.removed || candidate.trip == null) continue;
            var vehicle = donor.observations.vehicle(candidate, false, false);
            Map<String, Object> load = get(vehicle, "load");
            if (load != null && load.get("value") instanceof Number value) {
                double ratio = value.doubleValue() / donor.capacity;
                maxRatio = maxRatio == null ? ratio : Math.max(maxRatio, ratio);
            }
        }
        String terminalId = donor.stops.isEmpty() ? null : donor.stops.getLast().id();
        for (var entry : donor.observations.latestStop.entrySet()) {
            if (entry.getKey().equals(terminalId)) continue;
            var measurement = entry.getValue();
            if (measurement.conflict() || measurement.load() == null) continue;
            if (donor.second - measurement.second() >= FRESH_SECONDS) continue;
            double ratio = measurement.load() / donor.capacity;
            maxRatio = maxRatio == null ? ratio : Math.max(maxRatio, ratio);
        }
        return maxRatio;
    }

    static boolean hasSmartTransferRules(Map<String, Object> config, Map<String, Object> transferConfig) {
        if (transferConfig == null) return false;
        return transferConfig.get("max_donor_headway_seconds") != null
                || transferConfig.get("max_donor_load_ratio") != null
                || transferConfig.get("return_after_normal_trips") != null
                || Boolean.TRUE.equals(transferConfig.get("return_on_donor_overload"))
                || transferConfig.get("destination_reserve_vehicles") != null
                || (config != null && (config.get("peak_end_second") != null
                        || config.get("cabin_wave_drop_ratio") != null));
    }
}
