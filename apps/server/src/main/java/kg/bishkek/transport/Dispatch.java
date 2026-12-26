package kg.bishkek.transport;

import java.util.*;

import static kg.bishkek.transport.Json.*;
import static kg.bishkek.transport.Recommender.Option;
import static kg.bishkek.transport.Simulation.Command;

final class Dispatch {
    interface Scheduler { boolean schedule(Command command, Simulation.Result result); }
    record Decision(Map<String, Object> body, Map<String, Object> response, Map<String, Object> current) {}
    private final LiveRun run;
    final Map<String, Option> options = new LinkedHashMap<>();
    final LinkedHashMap<String, Decision> decisions = new LinkedHashMap<>();
    private final Map<String, Option> current = new LinkedHashMap<>();
    private final Map<String, String> acknowledged = new HashMap<>();

    Dispatch(LiveRun run) {
        this.run = run;
    }

    void register(Option option) {
        var item = option.dto();
        options.put(get(item, "id"), option);
        run.event(run.main.second, "RECOMMENDATION_CREATED", obj("recommendation_id", item.get("id"),
                "kind", item.get("kind"), "status", item.get("status")));
    }

    List<Map<String, Object>> refresh(List<Option> incoming) {
        var byKind = new LinkedHashMap<String, Option>();
        incoming.forEach(option -> byKind.put(get(option.dto(), "kind"), option));
        var iterator = current.entrySet().iterator();
        while (iterator.hasNext()) {
            var entry = iterator.next();
            var previous = entry.getValue();
            var old = previous.dto();
            var replacement = byKind.get(entry.getKey());
            if (replacement != null && second(old, "expires_at") > run.main.second
                    && equalOption(old, replacement.dto()) && Objects.equals(previous.command(), replacement.command())) {
                byKind.remove(entry.getKey());
                continue;
            }
            if (!"decided".equals(old.get("status"))) {
                old.put("status", "expired");
                run.event(run.main.second, "RECOMMENDATION_EXPIRED", obj("recommendation_id", old.get("id")));
            }
            iterator.remove();
        }
        byKind.forEach((kind, option) -> {
            option.dto().put("id", uuid5(run.id, "recommendation:" + (run.journal.size() + 1)));
            current.put(kind, option);
            register(option);
        });
        var visible = new LinkedHashMap<String, Map<String, Object>>();
        current.values().forEach(option -> visible.put(get(option.dto(), "id"), option.dto()));
        options.forEach((id, option) -> {
            if ("decided".equals(option.dto().get("status"))) visible.put(id, option.dto());
        });
        return visible.values().stream().map(item -> (Map<String, Object>) new LinkedHashMap<>(item)).toList();
    }

    private boolean equalOption(Map<String, Object> old, Map<String, Object> next) {
        return old.keySet().stream().filter(key -> !Set.of("id", "status", "expires_at").contains(key))
                .allMatch(key -> Objects.equals(old.get(key), next.get(key)));
    }

    Map<String, Object> previous(String key, Map<String, Object> body) {
        Decision existing = decisions.get(key);
        if (existing == null) return null;
        if (!existing.body().equals(body)) throw new ApiException(409, "Ключ идемпотентности уже использован для другого решения.");
        return existing.response();
    }

    Map<String, Object> decide(String key, Map<String, Object> body, Scheduler scheduler) {
        Option option = options.get(body.get("recommendation_id"));
        if (option == null) throw new ApiException(404, "Рекомендация не найдена.");
        var item = option.dto();
        if (!"available".equals(item.get("status"))) {
            throw new ApiException(409, Objects.requireNonNullElse(get(item, "unavailable_reason"),
                    "Рекомендация уже закрыта или устарела."));
        }
        Command command = option.command();
        String decisionId = uuid5(run.id, "decision:" + key);
        var decision = obj("id", decisionId, "run_id", run.id, "recommendation_id", item.get("id"),
                "choice", body.get("choice"), "reason", body.get("reason"), "actor", body.get("actor"),
                "decided_at", time(run.main.second), "execution_status", "not_applicable");
        if ("accept".equals(body.get("choice")) && command != null) {
            if (!scheduler.schedule(command, (at, applied) -> {
                String status = applied ? "applied" : "failed";
                decision.put("execution_status", status);
                run.event(at, "DECISION_EXECUTION", obj("decision_id", decisionId, "recommendation_id", item.get("id"),
                        "execution_status", status, "vehicle_id", command.vehicle(), "stop_id", command.stop(),
                        "source_route_id", command.source(), "destination_route_id", command.destination(), "message",
                        applied ? "Действие выполнено." : "Действие не выполнено до конца прогона."));
            })) throw new ApiException(409, "Рейс или резервная машина больше недоступны.");
            decision.put("execution_status", "pending");
        }
        item.put("status", "decided");
        var response = new LinkedHashMap<>(decision);
        decisions.put(key, new Decision(new LinkedHashMap<>(body), response, decision));
        run.event(run.main.second, "DECISION_RECORDED", obj("decision_id", decisionId, "recommendation_id", item.get("id"),
                "choice", decision.get("choice"), "execution_status", decision.get("execution_status"),
                "actor", decision.get("actor"), "reason", decision.get("reason"), "kind", item.get("kind"),
                "vehicle_id", command == null ? null : command.vehicle(), "stop_id", command == null ? null : command.stop(),
                "seconds", command == null ? null : command.seconds(),
                "source_route_id", command == null ? null : command.source(),
                "destination_route_id", command == null ? null : command.destination()));
        return response;
    }

    List<Map<String, Object>> commands() {
        var result = new ArrayList<Map<String, Object>>();
        for (var entry : decisions.sequencedValues().reversed()) {
            var decision = entry.current();
            Command command = options.get(decision.get("recommendation_id")).command();
            if (command == null || !Set.of("HOLD", "TRANSFER", "RETURN_TRANSFER").contains(command.kind())
                    || "not_applicable".equals(decision.get("execution_status"))
                    || ((String) decision.get("actor")).startsWith("policy:")) continue;
            result.add(obj("id", decision.get("id"), "kind", command.kind(), "vehicle_id", command.vehicle(),
                    "trip_id", command.trip(), "stop_id", command.stop(), "seconds", command.seconds(),
                    "source_route_id", command.source(), "destination_route_id", command.destination(),
                    "acknowledged_at", acknowledged.get(decision.get("id")), "execution_status", decision.get("execution_status")));
        }
        return result;
    }

    String originRoute(String vehicle, String currentRoute) {
        for (var entry : decisions.sequencedValues().reversed()) {
            var decision = entry.current();
            if (!"applied".equals(decision.get("execution_status"))) continue;
            Command command = options.get(decision.get("recommendation_id")).command();
            if (command != null && vehicle.equals(command.vehicle()) && currentRoute.equals(command.destination())
                    && "TRANSFER".equals(command.kind())) return command.source();
        }
        return null;
    }

    List<Map<String, Object>> holds(List<Map<String, Object>> vehicles) {
        var result = new ArrayList<Map<String, Object>>();
        for (var command : commands().reversed()) {
            if (!"HOLD".equals(command.get("kind")) || "failed".equals(command.get("execution_status"))) continue;
            String location = "pending".equals(command.get("execution_status")) ? "next_stop_id" : "stopped_at_id";
            if (vehicles.stream().anyMatch(v -> Objects.equals(v.get("vehicle_id"), command.get("vehicle_id"))
                    && Objects.equals(v.get("trip_id"), command.get("trip_id"))
                    && Objects.equals(v.get(location), command.get("stop_id")))) {
                result.add(obj("id", command.get("id"), "vehicle_id", command.get("vehicle_id"),
                        "stop_id", command.get("stop_id"), "seconds", command.get("seconds")));
            }
        }
        return result;
    }

    Map<String, Object> acknowledge(String id, String bus) {
        var command = commands().stream().filter(item -> id.equals(item.get("id")) && bus.equals(item.get("vehicle_id")))
                .findFirst().orElseThrow(() -> new ApiException(404, "Команда для этого автобуса не найдена."));
        if (command.get("acknowledged_at") == null) {
            String at = time(run.main.second);
            acknowledged.put(id, at);
            command.put("acknowledged_at", at);
            run.event(run.main.second, "DRIVER_COMMAND_ACKNOWLEDGED", obj("decision_id", id, "vehicle_id", bus));
        }
        return command;
    }

    int rejections() {
        return (int) decisions.values().stream().filter(item -> "reject".equals(item.body().get("choice"))).count();
    }
}
