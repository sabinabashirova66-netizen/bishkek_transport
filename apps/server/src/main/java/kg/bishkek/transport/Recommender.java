package kg.bishkek.transport;

import java.util.*;

import static kg.bishkek.transport.Json.*;
import static kg.bishkek.transport.Observations.Measurement;
import static kg.bishkek.transport.Simulation.Command;

final class Recommender {
    record Option(Map<String, Object> dto, Command command) {}
    private static final double ALERT_RATIO = 0.90;

    private Recommender() {}

    static List<Option> options(String run, Simulation line, List<String> holdStops, List<List<?>> turnbacks) {
        int second = line.second;
        var stops = line.stops.subList(0, line.stops.size() - 1).stream().map(Simulation.Stop::id).toList();
        var groups = new LinkedHashMap<String, List<Measurement>>();
        for (var item : line.observations.fullRoute) {
            if (item.second() > second - 1800 && stops.contains(item.stop())) {
                groups.computeIfAbsent(item.stop(), key -> new ArrayList<>()).add(item);
            }
        }
        double nominal = line.cycle / (60.0 * line.deployed());
        var recent = new LinkedHashMap<String, List<Measurement>>();
        var intervals = new HashMap<String, List<Double>>();
        var sustained = new LinkedHashSet<String>();
        var irregular = new LinkedHashSet<String>();
        boolean recurrent = false;
        for (var entry : groups.entrySet()) {
            String stop = entry.getKey();
            var items = entry.getValue();
            var current = items.stream().filter(item -> item.second() > second - 900).toList();
            current = current.subList(Math.max(0, current.size() - 5), current.size());
            recent.put(stop, current);
            var gaps = current.stream().map(Measurement::headway).filter(Objects::nonNull).sorted().toList();
            intervals.put(stop, gaps);
            if (gaps.size() >= 3 && gaps.size() == current.size() && gaps.getFirst() <= 0.65 * nominal
                    && gaps.getLast() >= 1.35 * nominal) irregular.add(stop);
            if (items.size() < 2 || current.isEmpty()) continue;
            var last = items.getLast();
            var previous = items.get(items.size() - 2);
            if (!last.trip().equals(previous.trip()) && high(last, line) && high(previous, line)
                    && (last.censored() || previous.censored())) {
                sustained.add(stop);
                recurrent |= items.stream().filter(item -> high(item, line)).map(item -> item.second() / 900)
                        .distinct().limit(2).count() >= 2;
            }
        }
        boolean missing = stops.stream().anyMatch(stop -> intervals.getOrDefault(stop, List.of()).size() < 3
                || recent.getOrDefault(stop, List.of()).stream().anyMatch(item -> item.load() == null
                || item.headway() == null));
        var visits = recent.values().stream().flatMap(Collection::stream).toList();
        boolean conflict = visits.stream().anyMatch(Measurement::conflict);
        boolean full = visits.stream().anyMatch(Measurement::censored);
        String risk = recurrent ? "Устойчивый риск нехватки мест подтверждён в нескольких окнах."
                : !sustained.isEmpty() ? "Повторная высокая загрузка и ограниченная посадка; проверяем устойчивость по окнам."
                : full ? "Замечена ограниченная посадка." : "Повторный дефицит мест не наблюдался.";
        String diagnosis = (irregular.isEmpty() ? "Сбой интервала не подтверждён." : "Обнаружен сбой интервала.")
                + " " + risk + " " + (missing ? "Данных для полной диагностики недостаточно."
                : "Есть свежие интервалы и замеры загрузки.");
        String focus = !sustained.isEmpty() ? sustained.getFirst() : !irregular.isEmpty() ? irregular.getFirst() : stops.getFirst();
        var observed = intervals.getOrDefault(focus, List.of());
        var focusVisits = recent.getOrDefault(focus, List.of());
        Double headway = observed.size() >= 3 && observed.size() == focusVisits.size()
                ? Observations.median(observed) : null;
        Double load = groups.getOrDefault(focus, List.of()).stream()
                .filter(item -> item.second() > second - 900 && item.load() != null)
                .reduce((first, secondItem) -> secondItem).map(item -> item.load() / line.capacity).orElse(null);
        Double demand = missing || full || conflict ? null : demand(groups, stops, second);
        Double capacityInterval = demand == null || demand == 0 ? null
                : 60 * number(line.config, "planning_load_ratio") * line.capacity / demand;
        Integer required = capacityInterval == null ? null : (int) Math.ceil(line.cycle / 60.0 / capacityInterval);

        String planning = required == null
                ? "Для расчёта дополнительных автобусов нужна положительная оценка потока по всем участкам без цензурирования."
                : String.format(Locale.ROOT,
                "D_max ≈ %.1f чел./ч, H_cap ≈ %.2f мин, N_req = %d, дополнительно %d машин при равномерном выпуске.",
                demand, capacityInterval, required, Math.max(0, required - line.deployed()));
        var evidence = visits.stream().map(Measurement::trip).distinct().toList();
        var ready = line.readyReserves();
        var factory = new Factory(run, second, evidence, ready.size(), full);
        var options = new ArrayList<Option>();
        var stay = new ArrayList<>(List.of("Текущие рейсы сохраняются."));
        if (headway != null && !missing && !full && sustained.isEmpty()) {
            double mean = observed.stream().mapToDouble(Double::doubleValue).average().orElseThrow();
            double variance = observed.stream().mapToDouble(gap -> (gap - mean) * (gap - mean)).average().orElseThrow();
            stay.add(String.format(Locale.ROOT, "Оценка среднего ожидания на %s: %.1f мин при случайном прибытии без отказов в посадке.",
                    focus, mean / 2 + variance / (2 * mean)));
        }
        options.add(factory.option("NO_ACTION", diagnosis, stay, headway, load, 0.0, null, null));

        Command hold = null;
        Double holdForecast = null;
        if (sustained.isEmpty() && !full && !missing) {
            for (var bus : line.buses) {
                if (bus.removed || bus.hold != null || bus.shortTurn != null || bus.next < 0 || bus.trip == null
                        || bus.departure > second || second >= bus.arrival) continue;
                String stop = line.stops.get(bus.next).id();
                if (!holdStops.contains(stop) || !irregular.contains(stop)) continue;
                var vehicleLoad = Json.<Map<String, Object>>get(line.observations.vehicle(bus, false, false), "load");
                if (vehicleLoad.get("value") == null || number(vehicleLoad, "value") >= ALERT_RATIO * line.capacity) continue;
                double gap = (bus.arrival - recent.get(stop).getLast().second()) / 60.0;
                if (gap > 0 && gap <= 0.65 * nominal) {
                    int delay = Math.min(Simulation.HOLD_LIMIT, (int) (60 * (nominal - gap)));
                    hold = new Command("HOLD", bus.id, stop, bus.trip, delay, null, null);
                    holdForecast = gap + delay / 60.0;
                    break;
                }
            }
        }
        String holdReason = hold != null ? null : !sustained.isEmpty() || full
                ? "Удержание исключено при риске нехватки мест."
                : "Нет подтверждённого короткого интервала, подходящего рейса или разрешённой остановки.";
        options.add(factory.option("HOLD", "Удержание для выравнивания короткого интервала.", List.of(
                "Только на разрешённой остановке и до 90 секунд. Следующий интервал может сократиться.",
                "Прогноз интервала отправления предполагает одинаковое время посадки. Загрузка после посадки неизвестна.",
                "Риск переполнения следует проверить на следующем рейсе; вместимость линии прежняя."),
                holdForecast, null, hold == null ? null : hold.seconds() / 60.0, holdReason, hold));
        String reserve = ready.isEmpty() ? null : ready.getFirst();
        String reserveBlock = line.buses.stream().filter(bus -> bus.reserve).map(line::reserveBlock)
                .filter(Objects::nonNull).distinct().reduce((a, b) -> a + ". " + b).orElse(null);
        String reserveReason = reserve == null ? Objects.requireNonNullElse(reserveBlock, "Нет готовой резервной машины.")
                : sustained.isEmpty() ? "Для пробного выпуска нужен повторный риск нехватки мест." : null;
        if (reserveReason == null && sustained.stream().allMatch(stop -> CabinWaveAnalyzer.isTransientWave(line, stop))) {
            reserveReason = "Волна салона: ожидается массовая высадка на следующей остановке без перегруза до неё.";
        }
        if (reserveReason == null) {
            Integer peakEnd = line.config.get("peak_end_second") instanceof Number n ? n.intValue() : null;
            int focusIndex = Math.max(0, stops.indexOf(focus));
            int eta = PeakEtaCalculator.etaToStopSeconds(line, 0, focusIndex);
            if (!PeakEtaCalculator.arrivesBeforePeakEnd(second, eta, peakEnd)) {
                reserveReason = "Резервный автобус не успеет доехать до проблемного участка до спада пика.";
            }
        }
        double newInterval = line.cycle / (60.0 * (line.deployed() + 1));
        options.add(factory.option("DISPATCH_RESERVE", risk, List.of(
                "Занимает одну машину до конца прогона. Действующие рейсы сохраняются.",
                "При равномерном выпуске риск может снизиться; фактические интервалы зависят от выпуска."),
                newInterval, demand == null ? null : Math.min(1, demand * newInterval / (60 * line.capacity)),
                0.0, reserveReason, reserveReason == null
                        ? new Command("DISPATCH_RESERVE", reserve, null, null, 0, null, null) : null));
        Double planInterval = required == null ? null : line.cycle / (60.0 * Math.max(line.deployed(), required));
        options.add(factory.option("PLAN_FREQUENCY_CHANGE",
                "Рассмотреть изменение плановой частоты; проверить снижение риска на контрольном прогоне.",
                List.of(planning, "Оценка для одинаковых автобусов. Проверить парк, смены, оборот и влияние на другие линии."),
                planInterval, planInterval == null ? null : Math.min(1, demand * planInterval / (60 * line.capacity)),
                0.0, null, null));

        var turn = turnbacks.stream().filter(item -> !sustained.isEmpty() && stops.indexOf(item.getFirst()) > stops.indexOf(focus)
                && ((Number) item.get(1)).intValue() > 0).findFirst().orElse(null);
        var origin = recent.getOrDefault(stops.getFirst(), List.of());
        Double shortGap = origin.isEmpty() ? null : (second + 1 - origin.getLast().second()) / 60.0;
        String turnReason = turn == null ? "Нет подтверждённого разрешённого разворота после проблемного участка."
                : reserve == null ? Objects.requireNonNullElse(reserveBlock, "Для сохранения дальних рейсов нужна готовая резервная машина.") : null;
        options.add(factory.option("SHORT_TURN", risk, List.of(
                "Один дополнительный укороченный рейс из резерва. Дальние остановки сохраняют полные рейсы.",
                "Интервал указан от последнего прибытия полного рейса на начальную остановку.",
                "Риск на общем участке может снизиться; эффект зависит от пунктов назначения."),
                shortGap, null, 0.0, turnReason, turnReason == null
                        ? new Command("SHORT_TURN", reserve, (String) turn.getFirst(), null,
                        ((Number) turn.get(1)).intValue(), null, null) : null));
        options.add(factory.option("PLAN_FEEDER", "Сравнить подвозящий маршрут в отдельном аналитическом сценарии.",
                List.of("Нужны подтверждённые пересадки, расписание и ресурсы. Возможны дополнительные ожидание и пересадки.",
                        "Эффект для основного маршрута зависит от числа пересаживающихся пассажиров.",
                        "Расход машин и эффект для других рейсов оцениваются при проектировании расписания."),
                null, null, null, demand == null || demand == 0
                        ? "Недостаточно пригодных оценок пассажиропотока по участкам." : null, null));
        return options;
    }

    private static boolean high(Measurement item, Simulation line) {
        return item.load() != null && item.load() >= ALERT_RATIO * line.capacity;
    }

    private static Double demand(Map<String, List<Measurement>> groups, List<String> stops, int second) {
        double demand = 0;
        for (String stop : stops) {
            var items = groups.getOrDefault(stop, List.of());
            var rates = new ArrayList<Double>();
            for (int i = 1; i < items.size(); i++) {
                var previous = items.get(i - 1);
                var item = items.get(i);
                if (previous.second() / 900 == second / 900 && item.second() / 900 == second / 900
                        && previous.load() != null && item.load() != null && item.headway() != null
                        && !previous.censored() && !item.censored()) rates.add(60 * item.load() / item.headway());
            }
            if (rates.size() < 3) return null;
            Collections.sort(rates);
            demand = Math.max(demand, Observations.median(rates));
        }
        return demand;
    }

    private record Factory(String run, int second, List<String> evidence, int reserves, boolean full) {
        Option option(String action, String reason, List<String> rules, Double interval, Double ratio, Double delay,
                      String unavailable, Command command) {
            var constraints = new ArrayList<>(List.of("Готовых резервных машин: " + reserves + "."));
            constraints.addAll(rules);
            constraints.add("Прогноз ориентировочный. Несколько наблюдений одного прогона; вероятность переполнения не оценена.");
            var forecast = unavailable == null ? obj(
                    "headway_minutes", estimate(interval, "minutes", "a4_headway", false),
                    "load_ratio", estimate(ratio, "ratio", "a4_load", full && action.equals("NO_ACTION")),
                    "capacity_risk", estimate(null, "probability", "a4_risk", false),
                    "in_vehicle_delay_minutes", estimate(delay, "minutes", "a4_action_delay", false)) : null;
            return new Option(obj("id", "", "run_id", run, "kind", action, "status",
                    unavailable == null ? "available" : "unavailable", "reason", reason, "evidence_ids", evidence,
                    "forecast", forecast, "constraints", constraints, "unavailable_reason", unavailable,
                    "calculation_version", "a4-v1", "expires_at", time(second + 300)), command);
        }
    }

    private static Map<String, Object> estimate(Double value, String unit, String source, boolean censored) {
        var dto = Observations.data(value, unit, source, null, censored);
        if (value != null) {
            dto.put("status", "estimated");
            dto.put("confidence", "low");
        }
        return dto;
    }
}
