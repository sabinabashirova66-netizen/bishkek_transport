package kg.bishkek.transport;

import java.math.BigInteger;
import java.util.*;

import static kg.bishkek.transport.Json.*;
import static kg.bishkek.transport.Simulation.Command;

final class LiveRun {
    static final List<String> POLICIES = List.of("FIXED", "HEADWAY", "CAPACITY_AWARE");
    static final Set<String> TERMINAL = Set.of("completed", "failed");

    final String id;
    final Map<String, Object> metadata;
    final Map<String, Object> parameters;
    final Simulation main;
    final Dispatch dispatch;
    final List<Map<String, Object>> journal = new ArrayList<>();
    final List<Map<String, Object>> operations = new ArrayList<>();
    final Map<String, Object> transfer;
    final String transferStop;
    private final boolean smartTransfer;
    private final Map<String, List<String>> holdStops = new HashMap<>();
    private final Map<String, Simulation> lines = new LinkedHashMap<>();
    private final List<List<?>> turnbacks;

    LiveRun(Map<String, Object> row) {
        id = get(row, "id");
        parameters = new LinkedHashMap<>(Json.<Map<String, Object>>get(row, "parameters"));
        var manifestConfig = Json.<Map<String, Object>>get(parameters, "config");
        var config = ScenarioInputs.defaults(manifestConfig);
        BigInteger seed = BigInteger.valueOf(((Number) row.get("seed")).longValue());
        main = new Simulation(config, manifestConfig, parameters, seed, "bus", this::event);
        lines.put(main.route, main);
        holdStops.put(main.route, get(parameters, "hold_stops"));
        turnbacks = get(parameters, "turnbacks");
        transfer = get(config, "transfer");
        smartTransfer = transfer != null && (config.get("peak_end_second") != null
                || config.get("cabin_wave_drop_ratio") != null || transfer.get("max_donor_headway_seconds") != null
                || transfer.get("max_donor_load_ratio") != null || transfer.get("return_after_normal_trips") != null
                || Boolean.TRUE.equals(transfer.get("return_on_donor_overload")) || destinationReserve() > 0);
        Map<String, Object> destination = get(parameters, "destination");
        if (transfer != null && destination != null) {
            String route = get(transfer, "destination_route_id");
            var targetConfig = new LinkedHashMap<>(config);
            targetConfig.putAll(obj("route_id", route, "cycle_minutes", transfer.get("destination_cycle_minutes"),
                    "active_vehicles", transfer.get("destination_vehicles"), "demand_passengers_per_hour",
                    transfer.get("destination_demand"), "reserve_vehicles", destinationReserve(), "reserve_constraints", null, "transfer", null));
            var target = new Simulation(targetConfig, ScenarioInputs.manifest(targetConfig), destination,
                    seed.add(BigInteger.ONE), "bus-32", (second, kind, payload) -> {
                payload.put("route_id", route);
                event(second, kind, payload);
            });
            lines.put(route, target);
            holdStops.put(route, get(destination, "hold_stops"));
            String point = get(transfer, "stop_id");
            transferStop = point != null && point.equals(main.stops.getLast().id())
                    && point.equals(target.stops.getFirst().id()) ? point : null;
        } else {
            transferStop = null;
        }

        metadata = Runs.metadata(row);
        metadata.put("simulation_time", time(0));
        metadata.put("speed", 1.0);
        if (metadata.get("manifest_hash") == null) {
            metadata.put("manifest_hash", sha256(main.manifestHash + ":" + parameters.get("input_hash")));
        }
        dispatch = new Dispatch(this);
        transition("created");
    }

    static LiveRun restore(Map<String, Object> row) {
        var run = new LiveRun(row);
        for (var operation : Json.<List<Map<String, Object>>>get(run.parameters, "operations")) {
            run.replay(operation);
            run.operations.add(operation);
        }
        return run;
    }

    void replay(Map<String, Object> operation) {
        switch ((String) operation.get("action")) {
            case "advance" -> advance(integer(operation, "seconds"));
            case "control" -> control(get(operation, "body"));
            case "recommendations" -> recommendations();
            case "decide" -> decide(get(operation, "key"), get(operation, "body"));
            case "send_command" -> send(get(operation, "body"));
            case "acknowledge" -> dispatch.acknowledge(get(operation, "decision_id"), get(operation, "vehicle_id"));
            case "fail" -> fail();
            default -> throw new IllegalArgumentException("Неизвестная команда в истории прогона");
        }
    }

    void event(int second, String kind, Map<String, Object> payload) {
        journal.add(obj("sequence", journal.size() + 1, "run_id", id, "occurred_at", time(second),
                "kind", kind, "payload", payload));
    }

    String status() { return get(metadata, "status"); }
    boolean terminal() { return TERMINAL.contains(status()); }
    boolean automatic() { return "automatic".equals(metadata.get("run_mode")); }

    private void transition(String status) {
        metadata.put("status", status);
        var payload = obj("status", status);
        if (status.equals("created") && automatic()) payload.put("manifest_hash", metadata.get("manifest_hash"));
        event(main.second, "RUN_STATUS", payload);
    }

    void control(Map<String, Object> body) {
        String next = switch (status() + ":" + body.get("action")) {
            case "created:run", "running:run", "paused:resume" -> "running";
            case "running:pause" -> "paused";
            default -> throw new ApiException(409, "Действие недоступно в текущем состоянии прогона");
        };
        if (body.get("speed") != null) metadata.put("speed", number(body, "speed"));
        if (!status().equals(next)) transition(next);
    }

    void advance(int seconds) {
        if (status().equals("created")) transition("running");
        if (terminal()) throw new ApiException(409, "Шаг недоступен после завершения прогона");
        int target = Math.min(Simulation.DURATION, main.second + seconds);
        if (lines.size() == 1) {
            main.advanceTo(target);
        } else {
            while (main.second < target) {
                int boundary = Math.min(target, lines.values().stream().mapToInt(Simulation::nextEvent).min().orElseThrow());
                for (var line : lines.values()) line.advanceTo(boundary);
            }
        }
        metadata.put("simulation_time", time(main.second));
        if (main.second == Simulation.DURATION) {
            lines.values().forEach(Simulation::finishCommands);
            transition("completed");
        }
        var options = recommendations();
        if (automatic()) policy(options);
    }

    void fail() {
        lines.values().forEach(Simulation::finishCommands);
        transition("failed");
        recommendations();
    }

    private int destinationReserve() {
        return transfer != null && transfer.get("destination_reserve_vehicles") instanceof Number reserve
                ? reserve.intValue() : 0;
    }

    private Simulation destination() {
        return transfer == null ? null : lines.get(transfer.get("destination_route_id"));
    }

    List<Map<String, Object>> recommendations() {
        if (terminal()) return dispatch.refresh(List.of());
        var options = Recommender.options(id, main, holdStops.get(main.route), turnbacks);
        var target = destination();
        if (smartTransfer && target != null) {
            var source = observedLine(main);
            var destination = observedLine(target);
            MultiLineRecommender.transfer(id, main.second, source, destination, transferStop, transferChecks(source))
                    .ifPresent(options::add);
            var reserve = MultiLineRecommender.reserve(id, main.second, source, destination, options);
            if (reserve.isPresent()) {
                options.removeIf(option -> "DISPATCH_RESERVE".equals(option.dto().get("kind")));
                options.add(reserve.get());
            }
        }
        return dispatch.refresh(options);
    }

    private MultiLineRecommender.Line observedLine(Simulation line) {
        var vehicles = line.buses.stream().filter(bus -> !bus.removed)
                .map(bus -> line.observations.vehicle(bus, terminal(), true)).toList();
        var priority = RoutePriorityScorer.score(line.second, line.capacity, line.observations.fullRoute,
                line.stops.getLast().id(), vehicles, line.measuredHeadway(), line.targetHeadway());
        return new MultiLineRecommender.Line(line.route, line.cycle, line.deployed(), vehicles,
                line.readyReserves(), priority);
    }

    // Replace the two checks with TransferRules and PeakEtaCalculator after A is merged.
    private MultiLineRecommender.Checks transferChecks(MultiLineRecommender.Line source) {
        return new MultiLineRecommender.Checks() {
            @Override public String donorBlock(String vehicle, String trip) {
                String block = main.transferBlock(main.bus(vehicle), trip, integer(transfer, "minimum_source_vehicles"));
                if (block != null) return block;
                return MultiLineRecommender.donorLimits(source, get(transfer, "max_donor_headway_seconds"),
                        get(transfer, "max_donor_load_ratio"));
            }

            @Override public String peakBlock(String vehicle) {
                Integer peak = get(main.config, "peak_end_second");
                if (peak == null) return null;
                String next = source.vehicles().stream().filter(item -> vehicle.equals(item.get("vehicle_id")))
                        .findFirst().map(item -> Json.<String>get(item, "next_stop_id")).orElse(null);
                var stops = main.stops.stream().map(Simulation.Stop::id).toList();
                int from = next == null ? stops.size() - 1 : Math.max(0, stops.indexOf(next) - 1);
                var delays = new HashMap<String, Integer>();
                main.delays().forEach(delay -> delays.put(get(delay, "from_stop_id"), integer(delay, "extra_seconds")));
                int leg = Math.max(1, main.cycle / (2 * (stops.size() - 1)));
                int eta = 0;
                for (int i = from; i < stops.size() - 1; i++) {
                    eta += leg + delays.getOrDefault(stops.get(i), 0);
                }
                return main.second + eta < peak ? null : "Автобус не успеет до спада пика.";
            }
        };
    }

    private boolean schedule(Command command, Simulation.Result result) {
        if ("TRANSFER".equals(command.kind())) {
            var target = destination();
            return target != null && Objects.equals(main.route, command.source())
                    && Objects.equals(target.route, command.destination()) && Objects.equals(transferStop, command.stop())
                    && transferStop != null && main.schedule(command, result, false, target,
                            integer(transfer, "minimum_source_vehicles"));
        }
        var line = command.source() == null ? main : lines.get(command.source());
        return line != null && line.schedule(command, result, false, null, 0);
    }

    private void policy(List<Map<String, Object>> options) {
        String policy = get(metadata, "policy");
        String actor = "policy:" + policy;
        var kinds = switch (policy) {
            case "HEADWAY" -> List.of("HOLD");
            case "CAPACITY_AWARE" -> List.of("DISPATCH_RESERVE", "HOLD");
            default -> List.<String>of();
        };
        String action = null;
        String decisionId = null;
        String reason = "Нет доступного действия для этой политики";
        if (terminal()) {
            reason = "Прогон завершён";
        } else if (kinds.isEmpty()) {
            reason = "FIXED сохраняет расписание без вмешательства";
        } else {
            var unavailable = new ArrayList<String>();
            for (String kind : kinds) {
                var option = options.stream().filter(item -> kind.equals(item.get("kind"))
                        && !"decided".equals(item.get("status"))).findFirst().orElse(null);
                if (option == null) continue;
                if ("available".equals(option.get("status"))) {
                    reason = get(option, "reason");
                    try {
                        var decision = dispatch.decide(actor + ":" + main.second, obj("recommendation_id", option.get("id"),
                                "choice", "accept", "actor", actor, "reason", reason), this::schedule);
                        decisionId = get(decision, "id");
                        action = kind;
                    } catch (ApiException error) {
                        if (error.status() != 409) throw error;
                        reason = error.getMessage();
                    }
                    break;
                }
                if (option.get("unavailable_reason") != null) unavailable.add(kind + ": " + option.get("unavailable_reason"));
            }
            if (decisionId == null && !unavailable.isEmpty()) reason = String.join("; ", unavailable);
        }
        event(main.second, "POLICY_STEP", obj("actor", actor, "decision_id", decisionId, "reason", reason, "action", action));
    }

    Map<String, Object> decide(String key, Map<String, Object> body) {
        var previous = dispatch.previous(key, body);
        if (previous != null) return previous;
        recommendations();
        return dispatch.decide(key, body, this::schedule);
    }

    Map<String, Object> send(Map<String, Object> body) {
        String recommendation = uuid5(id, encode(body));
        String key = "manual:" + recommendation;
        var decision = obj("recommendation_id", recommendation, "choice", "accept", "actor", "dispatcher", "reason", null);
        var previous = dispatch.previous(key, decision);
        if (previous != null) return previous;
        if (transfer == null) throw new ApiException(409, "Ручные команды доступны в сценарии двух линий.");
        String busId = get(body, "vehicle_id");
        String trip = get(body, "trip_id");
        String stop = get(body, "stop_id");
        var line = lines.values().stream().filter(item -> item.bus(busId) != null).findFirst().orElse(null);
        var bus = line == null ? null : line.bus(busId);
        if (bus == null || !Objects.equals(bus.trip, trip)) {
            throw new ApiException(409, "Выбранный автобус больше не выполняет указанный рейс.");
        }
        String kind = get(body, "kind");
        if ("RETURN_TRANSFER".equals(kind)) throw new ApiException(409, returnBlock(line, bus));
        var available = availability(line, bus, smartTransfer ? transferChecks(observedLine(main)) : null);
        boolean holding = "HOLD".equals(kind);
        String expected = holding ? get(available, "hold_stop_id") : transferStop;
        String reason = holding ? get(available, "hold_reason") : get(available, "transfer_reason");
        if (reason != null || !Objects.equals(expected, stop)) {
            throw new ApiException(409, Objects.requireNonNullElse(reason, "Остановка команды изменилась. Проверьте текущий рейс."));
        }
        String target = holding ? null : get(transfer, "destination_route_id");
        var command = new Command(kind, busId, stop, trip, holding ? 60 : 0, line.route, target);
        dispatch.register(new Recommender.Option(obj("id", recommendation, "run_id", id, "kind", kind,
                "status", "available", "reason", "Автобус " + busId, "evidence_ids", List.of(), "forecast", null,
                "constraints", List.of(), "unavailable_reason", null, "calculation_version", "dispatch-v1",
                "expires_at", time(main.second + 300)), command));
        return dispatch.decide(key, decision, (item, result) ->
                line.schedule(item, result, holding, lines.get(target), integer(transfer, "minimum_source_vehicles")));
    }

    private String returnBlock(Simulation line, Simulation.Bus bus) {
        if (terminal() || automatic()) return "Приём команд по этому прогону закрыт.";
        if (!smartTransfer || dispatch.originRoute(bus.id, line.route) == null) {
            return "Автобус должен находиться на принимающей линии после перевода.";
        }
        return "Сценарий пока не поддерживает возврат на точке перехода.";
    }

    private Map<String, Object> availability(Simulation line, Simulation.Bus bus, MultiLineRecommender.Checks checks) {
        if (terminal() || automatic()) {
            String closed = "Приём команд по этому прогону закрыт.";
            return obj("vehicle_id", bus.id, "hold_stop_id", null, "hold_reason", closed, "transfer_reason", closed);
        }
        String stop = bus.next >= 0 && bus.trip != null ? line.stops.get(bus.next).id() : null;
        String hold = stop != null && holdStops.get(line.route).contains(stop) ? line.holdBlock(bus, bus.trip, stop)
                : "Нет подходящего рейса до согласованной остановки удержания.";
        String move = transferStop == null ? "В сценарии нет согласованной точки перехода."
                : line != main ? "Автобус должен находиться на исходной линии."
                : line.transferBlock(bus, bus.trip, integer(transfer, "minimum_source_vehicles"));
        if (move == null && checks != null) {
            move = checks.donorBlock(bus.id, bus.trip);
            if (move == null) move = checks.peakBlock(bus.id);
        }
        var availability = obj("vehicle_id", bus.id, "hold_stop_id", hold == null ? stop : null, "hold_reason", hold,
                "transfer_reason", move);
        if (smartTransfer && dispatch.originRoute(bus.id, line.route) != null) {
            availability.put("return_reason", returnBlock(line, bus));
        }
        return availability;
    }

    List<Map<String, Object>> vehicles() {
        return lines.values().stream().flatMap(line -> line.buses.stream().filter(bus -> !bus.removed)
                .map(bus -> {
                    var vehicle = line.observations.vehicle(bus, terminal(), transfer != null);
                    String origin = smartTransfer ? dispatch.originRoute(bus.id, line.route) : null;
                    if (origin != null) vehicle.put("origin_route_id", origin);
                    return vehicle;
                })).toList();
    }

    Map<String, Object> snapshot() {
        var vehicles = vehicles();
        var measurements = lines.values().stream().flatMap(line -> line.observations.measurements.stream())
                .sorted(Comparator.comparingInt(Observations.Measurement::second)).map(Observations.Measurement::dto).toList();
        var observed = smartTransfer ? observedLine(main) : null;
        var checks = observed == null ? null : transferChecks(observed);
        var target = destination();
        var receiving = observed == null || target == null ? null : observedLine(target);
        var states = transfer == null ? List.of() : lines.values().stream().map(line -> {
            var state = obj("route_id", line.route, "active_vehicle_count", line.active(),
                    "target_headway_seconds", line.targetHeadway(), "measured_headway_seconds", line.measuredHeadway());
            var info = line == main ? observed : receiving;
            if (info != null) {
                state.put("priority_score", info.priority().score());
                if (info.priority().maxLoadRatio() != null) state.put("max_load_ratio", info.priority().maxLoadRatio());
                if (line == main) {
                    String reason = donorProtection(info, receiving);
                    if (reason != null) state.put("donor_protected_reason", reason);
                }
            }
            return state;
        }).toList();
        var available = transfer == null ? List.of() : lines.values().stream().flatMap(line -> line.buses.stream()
                .filter(bus -> !bus.removed).map(bus -> availability(line, bus, checks))).toList();
        var alerts = main.observations.alerts();
        if (receiving != null) alerts.addAll(target.observations.alerts());
        return obj("run_id", id, "sequence", journal.size(), "status", status(), "simulation_time", time(main.second),
                "vehicles", vehicles, "measurements", measurements, "estimates", main.observations.demand(),
                "alerts", alerts, "data_quality", main.observations.quality(vehicles),
                "road_delays", lines.values().stream().flatMap(line -> line.delays().stream()).toList(), "route_id", main.route,
                "target_headway_seconds", main.targetHeadway(), "active_vehicle_count", main.active(),
                "available_reserve_count", terminal() ? 0 : main.readyReserves().size(), "driver_holds",
                terminal() ? List.of() : dispatch.holds(vehicles), "driver_commands", dispatch.commands(), "lines", states,
                "command_availability", available, "transfer_stop_id", transferStop, "transfer_destination_route_id",
                transfer == null ? null : transfer.get("destination_route_id"));
    }

    private String donorProtection(MultiLineRecommender.Line source, MultiLineRecommender.Line receiving) {
        int minimum = integer(transfer, "minimum_source_vehicles");
        if (source.deployed() <= minimum) {
            return "Защита донора: на исходной линии должно остаться не менее " + minimum + " автобусов.";
        }
        String reason = MultiLineRecommender.donorLimits(source,
                get(transfer, "max_donor_headway_seconds"), get(transfer, "max_donor_load_ratio"));
        return reason == null && receiving != null ? MultiLineRecommender.priorityBlock(source, receiving) : reason;
    }

    Map<String, Object> metrics(String completedAt) {
        return Simulation.metrics(id, completedAt, dispatch.rejections(), List.copyOf(lines.values()));
    }
}
