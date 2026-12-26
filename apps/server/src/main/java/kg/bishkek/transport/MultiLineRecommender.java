package kg.bishkek.transport;

import java.util.*;

import static kg.bishkek.transport.Json.*;
import static kg.bishkek.transport.Recommender.Option;
import static kg.bishkek.transport.RoutePriorityScorer.Priority;
import static kg.bishkek.transport.Simulation.Command;

final class MultiLineRecommender {
    record Line(String route, int cycleSeconds, int deployed, List<Map<String, Object>> vehicles,
                List<String> readyReserves, Priority priority) {}

    interface Checks {
        String donorBlock(String vehicle, String trip);
        String peakBlock(String vehicle);
    }

    private MultiLineRecommender() {}

    static Optional<Option> transfer(String run, int now, Line source, Line destination, String stop, Checks checks) {
        if (!destination.priority().sustained()) return Optional.empty();
        var constraints = new ArrayList<>(List.of(priorityText(source, destination)));
        Double sourceMinutes = source.deployed() > 1 ? source.cycleSeconds() / (60.0 * (source.deployed() - 1)) : null;
        double destinationMinutes = destination.cycleSeconds() / (60.0 * (destination.deployed() + 1));
        if (sourceMinutes != null) constraints.add(String.format(Locale.ROOT,
                "После перевода интервал %s ≈ %.2f мин.", source.route(), sourceMinutes));
        constraints.add(String.format(Locale.ROOT, "После перевода интервал %s ≈ %.2f мин.",
                destination.route(), destinationMinutes));
        String reason = "Повторный риск нехватки мест на линии " + destination.route() + ".";
        String block = stop == null ? "В сценарии нет согласованной точки перехода."
                : !destination.readyReserves().isEmpty() ? "На принимающей линии есть готовый резерв."
                : priorityBlock(source, destination);
        Command command = null;
        if (block == null) {
            block = "Нет подходящего автобуса на рейсе исходной линии.";
            for (var vehicle : source.vehicles()) {
                String id = get(vehicle, "vehicle_id");
                String trip = get(vehicle, "trip_id");
                if (trip == null) continue;
                block = checks.donorBlock(id, trip);
                if (block != null) continue;
                block = checks.peakBlock(id);
                if (block != null) continue;
                command = new Command("TRANSFER", id, stop, trip, 0, source.route(), destination.route());
                break;
            }
        }
        return Optional.of(new Option(obj("id", "", "run_id", run, "kind", "TRANSFER",
                "status", command == null ? "unavailable" : "available", "reason", reason,
                "evidence_ids", destination.priority().evidenceIds(), "constraints", constraints,
                "unavailable_reason", block, "calculation_version", "multiline-v1", "expires_at", time(now + 300),
                "forecast", obj("headway_minutes", headway(destinationMinutes),
                        "source_headway_minutes", sourceMinutes == null ? null : headway(sourceMinutes),
                        "destination_headway_minutes", headway(destinationMinutes),
                        "load_ratio", null, "capacity_risk", null, "in_vehicle_delay_minutes", null)), command));
    }

    static Optional<Option> reserve(String run, int now, Line source, Line destination, List<Option> options) {
        if (!destination.priority().needsVehicle() || destination.readyReserves().isEmpty()) return Optional.empty();
        boolean sourceCanDispatch = options.stream().anyMatch(option -> "DISPATCH_RESERVE".equals(option.dto().get("kind"))
                && "available".equals(option.dto().get("status")));
        if (sourceCanDispatch && source.priority().score() >= destination.priority().score()) return Optional.empty();
        String vehicle = destination.readyReserves().getFirst();
        var command = new Command("DISPATCH_RESERVE", vehicle, null, null, 0, destination.route(), null);
        double minutes = destination.cycleSeconds() / (60.0 * (destination.deployed() + 1));
        return Optional.of(new Option(obj("id", "", "run_id", run, "kind", "DISPATCH_RESERVE", "status", "available",
                "reason", "Готовый резерв на линии " + destination.route() + ".",
                "evidence_ids", destination.priority().evidenceIds(), "constraints", List.of(priorityText(source, destination)),
                "unavailable_reason", null, "calculation_version", "multiline-v1", "expires_at", time(now + 300),
                "forecast", obj("headway_minutes", headway(minutes), "load_ratio", null, "capacity_risk", null,
                        "in_vehicle_delay_minutes", null)), command));
    }

    static String priorityBlock(Line source, Line destination) {
        return destination.priority().sustained() && source.priority().needsVehicle()
                && source.priority().score() >= destination.priority().score()
                ? "Защита донора: исходная линия тоже нуждается в автобусе и имеет не меньший приоритет." : null;
    }

    static String donorLimits(Line source, Number maxHeadway, Number maxLoad) {
        if (maxHeadway != null && (source.deployed() <= 1
                || (double) source.cycleSeconds() / (source.deployed() - 1) > maxHeadway.doubleValue())) {
            return "Защита донора: интервал исходной линии после перевода превысит допустимый.";
        }
        if (maxLoad != null && source.priority().maxLoadRatio() != null
                && source.priority().maxLoadRatio() > maxLoad.doubleValue()) {
            return "Защита донора: загрузка исходной линии превысила допустимую.";
        }
        return null;
    }

    static String priorityText(Line source, Line destination) {
        return String.format(Locale.ROOT, "Приоритет по наблюдениям: %s %.2f, %s %.2f.",
                source.route(), source.priority().score(), destination.route(), destination.priority().score());
    }

    static Map<String, Object> headway(double minutes) {
        var value = Observations.data(minutes, "minutes", "multiline_headway", null, false);
        value.put("status", "estimated");
        value.put("confidence", "low");
        return value;
    }
}
