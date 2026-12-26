package kg.bishkek.transport;

import java.util.*;

import static kg.bishkek.transport.Json.*;

final class Simulation {
    static final int DURATION = 7200;
    static final int HOLD_LIMIT = 90;
    record Stop(String id, double longitude, double latitude) {
        static Stop from(List<?> values) {
            return new Stop((String) values.get(0), ((Number) values.get(1)).doubleValue(),
                    ((Number) values.get(2)).doubleValue());
        }
    }
    record Command(String kind, String vehicle, String stop, String trip, int seconds,
                   String source, String destination) {}
    record Passenger(int second, int origin, int destination, int index) {}
    record Event(int second, int order, Kind kind, int index) {}
    enum Kind { DEMAND, START, ARRIVE, DEPART, RETURN, RESERVE_READY }
    record Hold(int stop, int seconds, boolean completeOnDeparture, Result result) {}
    record Transfer(Simulation destination, Result result, boolean returning) {
        Transfer(Simulation destination, Result result) {
            this(destination, result, false);
        }
    }
    record ShortTurn(int stop, int seconds) {}
    interface Result { void accept(int second, boolean applied); }

    static final class Bus {
        final String id;
        final List<Passenger> onboard = new ArrayList<>();
        String trip;
        boolean reserve;
        boolean removed;
        int tripCount;
        int stop;
        int next = -1;
        int start;
        int departure;
        int arrival;
        boolean holdActive;
        Hold hold;
        Result held;
        Result release;
        Transfer transfer;
        ShortTurn shortTurn;
        String originRoute;
        int normalTripsAfterTransfer;
        private boolean tripHadOverload;
        private Simulation originSimulation;
        private Map<String, Object> returnConfig;

        Bus(String id, boolean reserve) {
            this.id = id;
            this.reserve = reserve;
        }
    }

    final Map<String, Object> config;
    final List<Stop> stops;
    final List<Bus> buses = new ArrayList<>();
    final Observations observations;
    final String route;
    final int capacity;
    final int cycle;
    final String manifestHash;
    final java.math.BigInteger seed;
    private final RouteGeometry geometry;
    private final int legSeconds;
    private final List<Passenger> demand = new ArrayList<>();
    private final List<Deque<Passenger>> queues;
    private final int[][] traffic;
    private final int trafficWindow;
    private final PriorityQueue<Event> calendar = new PriorityQueue<>(Comparator.comparingInt(Event::second)
            .thenComparingInt(event -> event.kind() == Kind.DEMAND ? 0 : 1).thenComparingInt(Event::order));
    private final List<Integer> originArrivals = new ArrayList<>();
    private final List<Integer> boardedWaits = new ArrayList<>();
    private final Set<Integer> firstAttempts = new HashSet<>();
    private final Set<String> overloadedTrips = new HashSet<>();
    private int missedFirst;
    private int servedBusSeconds;
    private int fleetChanged;
    private int order;
    int second;

    Simulation(Map<String, Object> config, Map<String, Object> manifestConfig, Map<String, Object> inputs,
               java.math.BigInteger seed, String prefix, Observations.EventSink sink) {
        this.config = config;
        this.seed = seed;
        route = get(config, "route_id");
        capacity = integer(config, "capacity");
        cycle = integer(config, "cycle_minutes") * 60;
        stops = Json.<List<List<?>>>get(inputs, "stops").stream().map(Stop::from).toList();
        Map<String, Object> path = get(inputs, "geometry");
        geometry = path == null ? null : new RouteGeometry(get(path, "coordinates"), stops);
        observations = new Observations(this, get(inputs, "direction_id"), sink);
        int legs = stops.size() - 1;
        legSeconds = Math.max(1, cycle / (2 * legs));
        int active = integer(config, "active_vehicles");
        int reserve = integer(config, "reserve_vehicles");
        queues = new ArrayList<>(stops.size());
        for (int i = 0; i <= legs; i++) queues.add(new ArrayDeque<>());
        for (int i = 0; i < active + reserve; i++) {
            buses.add(new Bus(String.format(Locale.ROOT, "%s-%02d", prefix, i + 1), i >= active));
        }

        PythonRandom demandRandom = new PythonRandom("demand:" + seed);
        double at = 0;
        double rate = number(config, "demand_passengers_per_hour") / 3600;
        while (true) {
            at += -Math.log(1 - demandRandom.nextDouble()) / rate;
            if (at >= DURATION) break;
            double draw = demandRandom.nextDouble() * (legs * (legs + 1) / 2);
            int origin = 0;
            int cumulative = legs;
            while (draw >= cumulative) cumulative += legs - (++origin);
            int destination = origin + 1 + demandRandom.below(legs - origin);
            int index = demand.size();
            demand.add(new Passenger((int) at, origin, destination, index));
            schedule((int) at, Kind.DEMAND, index);
        }

        PythonRandom trafficRandom = new PythonRandom("traffic:" + seed);
        int delay = integer(config, "alternating_delay_seconds");
        int jitter = integer(config, "traffic_jitter_seconds");
        trafficWindow = delay == 0 ? 300 : 60;
        traffic = new int[(DURATION + trafficWindow - 1) / trafficWindow][legs];
        for (int bucket = 0; bucket < traffic.length; bucket++) {
            for (int leg = 0; leg < legs; leg++) {
                boolean delayed = leg == 0 && ((int) (bucket * trafficWindow / ((double) cycle / active))) % 2 != 0;
                traffic[bucket][leg] = trafficRandom.below(jitter + 1) + (delayed ? delay : 0);
            }
        }
        for (int i = 0; i < active; i++) schedule(i * cycle / active, Kind.START, i);
        manifestHash = sha256(sorted(List.of(manifestConfig, stops.stream().map(Stop::id).toList(), seed,
                DURATION, trafficWindow, demand.stream().map(p -> List.of(p.second(), p.origin(), p.destination())).toList(),
                traffic)));
    }

    private void schedule(int at, Kind kind, int index) {
        calendar.add(new Event(at, order++, kind, index));
    }

    int nextEvent() {
        return calendar.isEmpty() ? DURATION : calendar.element().second();
    }

    void advanceTo(int target) {
        while (!calendar.isEmpty() && nextEvent() <= target) {
            Event event = calendar.remove();
            second = event.second();
            int index = event.index();
            switch (event.kind()) {
                case DEMAND -> {
                    Passenger passenger = demand.get(index);
                    queues.get(passenger.origin()).add(passenger);
                }
                case START, ARRIVE -> arrive(index, event.kind() == Kind.START);
                case DEPART -> depart(index);
                case RETURN -> returnBus(index);
                case RESERVE_READY -> {
                    buses.get(index).reserve = true;
                    buses.get(index).shortTurn = null;
                }
            }
        }
        second = target;
    }

    private void arrive(int index, boolean beginning) {
        Bus bus = buses.get(index);
        if (bus.removed) return;
        if (beginning) {
            bus.trip = bus.id + "-trip-" + ++bus.tripCount;
            bus.start = second;
            bus.stop = 0;
            bus.tripHadOverload = false;
        } else {
            bus.stop = bus.next;
        }
        List<Passenger> leaving = bus.onboard.stream().filter(p -> p.destination() == bus.stop).toList();
        bus.onboard.removeAll(leaving);
        int terminalIndex = bus.shortTurn == null ? stops.size() - 1 : bus.shortTurn.stop();
        boolean terminal = bus.stop == terminalIndex;
        if (beginning && bus.shortTurn == null) originArrivals.add(second);
        int free = capacity - bus.onboard.size();
        List<Passenger> boarding = new ArrayList<>();
        if (!terminal) {
            Deque<Passenger> waiting = new ArrayDeque<>();
            for (Passenger passenger : queues.get(bus.stop)) {
                if (passenger.destination() > terminalIndex) {
                    waiting.add(passenger);
                    continue;
                }
                boolean first = firstAttempts.add(passenger.index());
                if (boarding.size() < free) {
                    bus.onboard.add(passenger);
                    boarding.add(passenger);
                    boardedWaits.add(second - passenger.second());
                } else {
                    waiting.add(passenger);
                    overloadedTrips.add(bus.trip);
                    if (first) missedFirst++;
                }
            }
            queues.set(bus.stop, waiting);
        }

        int dwell = 5 + 2 * boarding.size() + leaving.size();
        if (bus.hold != null && bus.hold.stop() == bus.stop) {
            Hold hold = bus.hold;
            if (hold.completeOnDeparture() && !terminal) bus.held = hold.result();
            else hold.result().accept(second, !terminal);
            if (!terminal) {
                dwell += hold.seconds();
                bus.holdActive = true;
            }
            bus.hold = null;
        }
        if (beginning && bus.release != null) {
            bus.release.accept(second, true);
            bus.release = null;
        }
        bus.next = terminal ? -1 : bus.stop + 1;
        bus.departure = bus.arrival = second + dwell;
        observations.observe(bus, beginning, terminal, boarding, leaving);
        if (bus.originRoute != null && !observations.measurements.isEmpty()) {
            var latest = observations.measurements.getLast();
            if (bus.trip.equals(latest.trip()) && (latest.censored()
                    || (latest.load() != null && latest.load() + 1e-9 >= 0.90 * capacity))) {
                bus.tripHadOverload = true;
            }
        }
        schedule(bus.departure, terminal ? Kind.RETURN : Kind.DEPART, index);
    }

    private void depart(int index) {
        Bus bus = buses.get(index);
        bus.holdActive = false;
        if (bus.held != null) {
            bus.held.accept(second, true);
            bus.held = null;
        }
        bus.arrival = second + legSeconds + currentTraffic()[bus.stop];
        schedule(bus.arrival, Kind.ARRIVE, index);
    }

    private void returnBus(int index) {
        Bus bus = buses.get(index);
        if (bus.removed) return;
        servedBusSeconds += second - bus.start;
        bus.trip = null;
        if (bus.originRoute != null) {
            if (bus.tripHadOverload) bus.normalTripsAfterTransfer = 0;
            else bus.normalTripsAfterTransfer++;
            bus.tripHadOverload = false;
        }
        if (bus.transfer != null) {
            Transfer transfer = bus.transfer;
            bus.transfer = null;
            executeTransfer(bus, transfer.destination(), transfer.result(), transfer.returning());
        } else if (shouldAutoReturn(bus)) {
            executeTransfer(bus, bus.originSimulation, null, true);
        } else if (bus.shortTurn != null) {
            schedule(second + bus.shortTurn.seconds(), Kind.RESERVE_READY, index);
        } else {
            schedule(Math.max(second + cycle / 4, bus.start + cycle), Kind.START, index);
        }
    }

    private void executeTransfer(Bus bus, Simulation destination, Result result, boolean returning) {
        bus.removed = true;
        fleetChanged = second;
        destination.fleetChanged = second;
        Bus incoming = new Bus(bus.id, false);
        incoming.tripCount = bus.tripCount;
        incoming.release = result;
        if (!returning) {
            incoming.originRoute = route;
            incoming.originSimulation = this;
            incoming.returnConfig = get(config, "transfer");
        }
        destination.buses.add(incoming);
        destination.schedule(second, Kind.START, destination.buses.size() - 1);
    }

    private boolean shouldAutoReturn(Bus bus) {
        if (bus.originRoute == null || bus.originSimulation == null || bus.returnConfig == null) return false;
        if (bus.returnConfig.get("return_after_normal_trips") instanceof Number trips
                && bus.normalTripsAfterTransfer >= trips.intValue()) {
            return true;
        }
        return Boolean.TRUE.equals(bus.returnConfig.get("return_on_donor_overload"))
                && TransferRules.hasDonorOverload(bus.originSimulation);
    }

    Bus bus(String identifier) {
        return buses.stream().filter(b -> !b.removed && b.id.equals(identifier)).findFirst().orElse(null);
    }

    private boolean busy(Bus bus) {
        return bus.hold != null || bus.held != null || bus.transfer != null || bus.shortTurn != null;
    }

    String holdBlock(Bus bus, String trip, String stop) {
        if (bus == null || bus.trip == null || !bus.trip.equals(trip) || bus.next < 0
                || bus.next == stops.size() - 1 || !stops.get(bus.next).id().equals(stop)) {
            return "Нет подходящего рейса до указанной остановки.";
        }
        return busy(bus) ? "У автобуса уже есть незавершённое действие." : null;
    }

    int pendingTransfers() {
        return (int) buses.stream().filter(item -> !item.removed && item.transfer != null).count();
    }

    String baseTransferBlock(Bus bus, String trip, int minimum) {
        if (bus == null || bus.removed || bus.reserve || bus.trip == null || !bus.trip.equals(trip)) {
            return "Нет подходящего автобуса на рейсе исходной линии.";
        }
        if (busy(bus)) return "У автобуса уже есть незавершённое действие.";
        return deployed() - pendingTransfers() <= minimum
                ? "На исходной линии должно остаться не менее " + minimum + " автобусов." : null;
    }

    String transferBlock(Bus bus, String trip, int minimum) {
        Map<String, Object> transferConfig = get(config, "transfer");
        if (TransferRules.hasSmartTransferRules(config, transferConfig)) {
            var effective = new LinkedHashMap<>(transferConfig);
            effective.put("minimum_source_vehicles", minimum);
            return TransferRules.donorBlock(this, bus, trip, effective);
        }
        return baseTransferBlock(bus, trip, minimum);
    }

    String returnTransferBlock(Bus bus, Simulation origin) {
        if (bus == null || bus.removed || bus.reserve || bus.trip == null) {
            return "Нет подходящего автобуса на рейсе принимающей линии.";
        }
        if (origin == null || bus.originRoute == null || !bus.originRoute.equals(origin.route)) {
            return "Автобус должен находиться на принимающей линии после перевода.";
        }
        return busy(bus) ? "У автобуса уже есть незавершённое действие." : null;
    }

    boolean scheduleReturnTransfer(Bus bus, Simulation origin, Result result) {
        if (second + 1 > DURATION || returnTransferBlock(bus, origin) != null) return false;
        bus.transfer = new Transfer(origin, result, true);
        return true;
    }

    boolean schedule(Command command, Result result, boolean manualHold, Simulation destination, int minimum) {
        if (second + 1 > DURATION) return false;
        Bus bus = bus(command.vehicle());
        if (bus == null) return false;
        return switch (command.kind()) {
            case "TRANSFER" -> {
                if (destination == null || transferBlock(bus, command.trip(), minimum) != null) yield false;
                bus.transfer = new Transfer(destination, result);
                yield true;
            }
            case "HOLD" -> {
                if (command.seconds() <= 0 || command.seconds() > HOLD_LIMIT || busy(bus)
                        || !Objects.equals(bus.trip, command.trip()) || bus.next < 0
                        || !stops.get(bus.next).id().equals(command.stop())) yield false;
                bus.hold = new Hold(bus.next, command.seconds(), manualHold, result);
                yield true;
            }
            default -> {
                if (!bus.reserve || reserveBlock(bus) != null) yield false;
                if ("SHORT_TURN".equals(command.kind())) {
                    int turn = -1;
                    for (int i = 1; i < stops.size() - 1; i++) {
                        if (stops.get(i).id().equals(command.stop())) turn = i;
                    }
                    if (turn < 0) yield false;
                    bus.shortTurn = new ShortTurn(turn, command.seconds());
                }
                bus.reserve = false;
                bus.release = result;
                schedule(second + 1, Kind.START, buses.indexOf(bus));
                yield true;
            }
        };
    }

    void finishCommands() {
        for (Bus bus : buses) {
            if (bus.hold != null) bus.hold.result().accept(second, false);
            if (bus.held != null) bus.held.accept(second, false);
            if (bus.transfer != null && bus.transfer.result() != null) bus.transfer.result().accept(second, false);
            if (bus.release != null) bus.release.accept(second, false);
            bus.hold = null;
            bus.held = null;
            bus.transfer = null;
            bus.release = null;
        }
    }

    List<String> readyReserves() {
        return buses.stream().filter(bus -> bus.reserve && reserveBlock(bus) == null).map(bus -> bus.id).toList();
    }

    String reserveBlock(Bus bus) {
        Map<String, Object> rules = get(config, "reserve_constraints");
        if (rules == null) return null;
        Map<String, Map<String, Object>> vehicles = get(rules, "vehicles");
        Map<String, Object> vehicle = vehicles.get(bus.id);
        if (vehicle == null) return "Нет параметров резервной машины";
        if (rules.get("max_vehicle_length_m") != null && (vehicle.get("length_m") == null ||
                number(vehicle, "length_m") > number(rules, "max_vehicle_length_m"))) {
            return "Длина машины неизвестна или превышает предел маршрута";
        }
        if (Boolean.TRUE.equals(rules.get("require_route_passable")) &&
                !Boolean.TRUE.equals(vehicle.get("route_passable"))) {
            return "Проходимость маршрута для машины не подтверждена";
        }
        int assignment = Math.max(cycle, DURATION - second - 1);
        if (rules.get("energy_per_cycle_percent") != null) {
            double required = Math.ceil((double) assignment / cycle) * number(rules, "energy_per_cycle_percent")
                    + ((Number) rules.getOrDefault("minimum_remaining_charge_percent", 0)).doubleValue();
            if (vehicle.get("charge_percent") == null || number(vehicle, "charge_percent") < required) {
                return "Заряд неизвестен или недостаточен для работы на линии";
            }
        }
        if (Boolean.TRUE.equals(rules.get("require_driver")) &&
                (!Boolean.TRUE.equals(vehicle.get("driver_available")) || vehicle.get("driver_shift_end_second") == null
                        || integer(vehicle, "driver_shift_end_second") < second + 1 + assignment)) {
            return "Нет доступного водителя с достаточным временем до конца смены";
        }
        return null;
    }

    int active() {
        return (int) buses.stream().filter(bus -> !bus.reserve && !bus.removed).count();
    }

    int deployed() {
        return (int) buses.stream().filter(bus -> !bus.reserve && !bus.removed && bus.shortTurn == null).count();
    }

    Integer measuredHeadway() {
        int size = originArrivals.size();
        if (size < 2 || originArrivals.get(size - 2) < fleetChanged) return null;
        return originArrivals.getLast() - originArrivals.get(size - 2);
    }

    Double targetHeadway() {
        int deployed = deployed();
        return deployed > 0 ? (double) cycle / deployed : null;
    }

    int legSeconds() {
        return legSeconds;
    }

    int[] currentTraffic() {
        return traffic[Math.min(second / trafficWindow, traffic.length - 1)];
    }

    List<Map<String, Object>> delays() {
        var delays = new ArrayList<Map<String, Object>>();
        int[] current = currentTraffic();
        for (int leg = 0; leg < current.length; leg++) {
            if (current[leg] > 0) delays.add(obj("from_stop_id", stops.get(leg).id(), "to_stop_id",
                    stops.get(leg + 1).id(), "base_seconds", legSeconds, "extra_seconds", current[leg]));
        }
        return delays;
    }

    Map<String, Object> position(Bus bus) {
        if (bus.trip == null) return null;
        Stop from = stops.get(bus.stop);
        if (bus.next < 0 || second <= bus.departure || bus.arrival <= bus.departure) {
            return obj("longitude", from.longitude(), "latitude", from.latitude());
        }
        double fraction = (double) (second - bus.departure) / (bus.arrival - bus.departure);
        if (geometry != null) return geometry.position(bus.stop, bus.next, fraction);
        Stop to = stops.get(bus.next);
        return obj("longitude", from.longitude() + (to.longitude() - from.longitude()) * fraction,
                "latitude", from.latitude() + (to.latitude() - from.latitude()) * fraction);
    }

    static Map<String, Object> metrics(String run, String completed, int rejected, List<Simulation> lines) {
        List<Integer> waits = new ArrayList<>();
        List<Integer> gaps = new ArrayList<>();
        int busSeconds = 0;
        int attempts = 0;
        int missed = 0;
        int overloaded = 0;
        for (Simulation line : lines) {
            waits.addAll(line.boardedWaits);
            for (var queue : line.queues) {
                for (Passenger passenger : queue) waits.add(DURATION - passenger.second());
            }
            for (int i = 1; i < line.originArrivals.size(); i++) {
                gaps.add(line.originArrivals.get(i) - line.originArrivals.get(i - 1));
            }
            busSeconds += line.servedBusSeconds;
            for (Bus bus : line.buses) if (bus.trip != null) busSeconds += DURATION - bus.start;
            attempts += line.firstAttempts.size();
            missed += line.missedFirst;
            overloaded += line.overloadedTrips.size();
        }
        Collections.sort(waits);
        Collections.sort(gaps);
        return obj("run_id", run, "completed_at", completed, "mean_wait_minutes", meanMinutes(waits),
                "p90_wait_minutes", percentileMinutes(waits, 0.90), "missed_first_boarding_ratio",
                attempts == 0 ? 0.0 : (double) missed / attempts, "passenger_wait_minutes",
                waits.stream().mapToLong(Integer::longValue).sum() / 60.0, "overloaded_trip_count", overloaded,
                "mean_headway_minutes", meanMinutes(gaps), "p95_headway_minutes", percentileMinutes(gaps, 0.95),
                "bus_hours", busSeconds / 3600.0, "decision_rejection_count", rejected);
    }

    private static double meanMinutes(List<Integer> values) {
        return values.stream().mapToInt(Integer::intValue).average().orElse(0) / 60;
    }

    private static double percentileMinutes(List<Integer> values, double percentile) {
        return values.isEmpty() ? 0 : values.get((int) Math.ceil(percentile * values.size()) - 1) / 60.0;
    }
}
