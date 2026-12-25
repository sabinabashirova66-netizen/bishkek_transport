package kg.bishkek.transport;

import java.util.*;

import static kg.bishkek.transport.Json.*;

final class ScenarioInputs {
    static final List<String> MODES = List.of("door", "fare_complete", "fare_partial", "sensor_failure");
    private static final Map<String, Object> DEFAULTS = obj("traffic_jitter_seconds", 90, "alternating_delay_seconds", 0,
            "door_counter_failure", false, "observation_mode", "door", "fare_miss_rate", 0.0,
            "reserve_constraints", null, "transfer", null, "peak_end_second", null, "cabin_wave_drop_ratio", null);
    private static final Set<String> OPTIONAL_TRANSFER = Set.of("max_donor_headway_seconds", "max_donor_load_ratio",
            "return_after_normal_trips", "return_on_donor_overload", "destination_reserve_vehicles");
    private static final Set<String> POSITIVE = Set.of("capacity", "demand_passengers_per_hour", "cycle_minutes", "active_vehicles");
    private static final Set<String> NON_NEGATIVE = Set.of("reserve_vehicles", "traffic_jitter_seconds", "alternating_delay_seconds");
    static final Map<String, Object> LABELS = obj("observation_mode", "Источник наблюдений",
            "fare_miss_rate", "Доля пропусков регистрации", "door_counter_failure", "Отказ дверных счётчиков",
            "alternating_delay_seconds", "Задержка, с", "capacity", "Вместимость автобуса, чел.",
            "demand_passengers_per_hour", "Сценарный спрос, чел./ч", "cycle_minutes", "Время оборота, мин.",
            "active_vehicles", "Автобусы на линии", "reserve_vehicles", "Резервные автобусы",
            "planning_load_ratio", "Плановая доля заполнения");

    private ScenarioInputs() {}

    static Map<String, Object> defaults(Map<String, Object> config) {
        var result = new LinkedHashMap<>(DEFAULTS);
        result.putAll(config);
        return result;
    }

    static Map<String, Object> manifest(Map<String, Object> config) {
        var result = new LinkedHashMap<>(config);
        DEFAULTS.forEach((key, value) -> {
            Object actual = result.get(key);
            if (Objects.equals(actual, value) || (actual instanceof Number a && value instanceof Number b
                    && a.doubleValue() == b.doubleValue())) result.remove(key);
        });
        if (result.get("transfer") instanceof Map<?, ?> raw) {
            var cleaned = new LinkedHashMap<String, Object>();
            raw.forEach((key, value) -> {
                String name = String.valueOf(key);
                if (!OPTIONAL_TRANSFER.contains(name) || value != null) cleaned.put(name, value);
            });
            result.put("transfer", cleaned);
        }
        return result;
    }

    static Map<String, Object> apply(Map<String, Object> preset, Map<String, Object> overrides) {
        var values = defaults(preset);
        if (overrides.containsKey("observation_mode")) values.put("fare_miss_rate", 0.0);
        var errors = new LinkedHashMap<String, Object>();
        for (var entry : overrides.entrySet()) {
            String field = entry.getKey();
            Object value = entry.getValue();
            String error;
            if (POSITIVE.contains(field) || NON_NEGATIVE.contains(field)) {
                if (!(value instanceof Integer || value instanceof Long || value instanceof java.math.BigInteger)) {
                    error = "Введите целое число.";
                } else {
                    double n = ((Number) value).doubleValue();
                    boolean positive = POSITIVE.contains(field);
                    double limit = switch (field) {
                        case "traffic_jitter_seconds", "alternating_delay_seconds" -> 600;
                        default -> Integer.MAX_VALUE;
                    };
                    error = n < (positive ? 1 : 0) ? positive ? "Введите число больше нуля." : "Введите неотрицательное число."
                            : n > limit ? "Значение превышает допустимый максимум." : null;
                }
            } else {
                error = switch (field) {
                    case "planning_load_ratio", "fare_miss_rate" -> {
                        if (!(value instanceof Number n) || !Double.isFinite(n.doubleValue())) yield "Введите число.";
                        double minimum = field.equals("planning_load_ratio") ? Double.MIN_VALUE : 0;
                        yield n.doubleValue() < minimum ? minimum == 0 ? "Введите неотрицательное число." : "Введите число больше нуля."
                                : n.doubleValue() > 1 ? "Значение превышает допустимый максимум." : null;
                    }
                    case "door_counter_failure" -> value instanceof Boolean ? null : "Выберите состояние счётчиков.";
                    case "observation_mode" -> value != null && MODES.contains(value) ? null : "Выберите источник из списка.";
                    default -> throw new ApiException(422, "Некорректные параметры сценария");
                };
            }
            if (error != null) errors.put(field, error);
            else if (Set.of("planning_load_ratio", "fare_miss_rate").contains(field)) {
                values.put(field, ((Number) value).doubleValue());
            } else {
                values.put(field, value);
            }
        }
        if (!errors.isEmpty()) fieldErrors(errors);
        if ((long) integer(values, "active_vehicles") + integer(values, "reserve_vehicles") > 100) {
            String error = "На линии и в резерве может быть не более 100 автобусов суммарно.";
            errors.put("active_vehicles", error);
            errors.put("reserve_vehicles", error);
        }
        if (integer(values, "demand_passengers_per_hour") > 20000) {
            errors.put("demand_passengers_per_hour", "Спрос должен быть не больше 20 000 чел./ч.");
        }
        if (integer(values, "cycle_minutes") > 1440) {
            errors.put("cycle_minutes", "Время оборота должно быть не больше 1440 минут.");
        }
        if (number(values, "fare_miss_rate") > 0 && !"fare_partial".equals(values.get("observation_mode"))) {
            errors.put("fare_miss_rate", "Пропуски допустимы только для неполной регистрации");
        }
        validateOptionalFields(values, errors);
        if (!errors.isEmpty()) fieldErrors(errors);
        return values;
    }

    static void validate(Map<String, Object> config) {
        var errors = new LinkedHashMap<String, Object>();
        validateOptionalFields(defaults(config), errors);
        if (!errors.isEmpty()) fieldErrors(errors);
    }

    private static void validateOptionalFields(Map<String, Object> values, Map<String, Object> errors) {
        Object peak = values.get("peak_end_second");
        if (peak != null) {
            if (!isWholeInteger(peak)) errors.put("peak_end_second", "Введите целое число.");
            else {
                long n = ((Number) peak).longValue();
                if (n < 1 || n > Simulation.DURATION) {
                    errors.put("peak_end_second", "Секунда окончания пика должна быть в диапазоне 1..7200.");
                }
            }
        }
        Object wave = values.get("cabin_wave_drop_ratio");
        if (wave != null) {
            if (!isFiniteNumber(wave)) errors.put("cabin_wave_drop_ratio", "Введите число.");
            else {
                double n = ((Number) wave).doubleValue();
                if (n <= 0 || n > 1) errors.put("cabin_wave_drop_ratio", "Порог волны салона должен быть в диапазоне (0, 1].");
            }
        }
        Object rawTransfer = values.get("transfer");
        if (rawTransfer instanceof Map<?, ?> transfer) {
            Object maxHeadway = transfer.get("max_donor_headway_seconds");
            if (maxHeadway != null && (!isWholeInteger(maxHeadway) || ((Number) maxHeadway).longValue() < 1)) {
                errors.put("transfer.max_donor_headway_seconds", "Введите целое число больше нуля.");
            }
            Object maxLoad = transfer.get("max_donor_load_ratio");
            if (maxLoad != null) {
                if (!isFiniteNumber(maxLoad) || ((Number) maxLoad).doubleValue() <= 0 || ((Number) maxLoad).doubleValue() > 1) {
                    errors.put("transfer.max_donor_load_ratio", "Предельная загрузка донора должна быть в диапазоне (0, 1].");
                }
            }
            Object returnTrips = transfer.get("return_after_normal_trips");
            if (returnTrips != null && (!isWholeInteger(returnTrips) || ((Number) returnTrips).longValue() < 1)) {
                errors.put("transfer.return_after_normal_trips", "Введите целое число больше нуля.");
            }
            Object returnOnOverload = transfer.get("return_on_donor_overload");
            if (returnOnOverload != null && !(returnOnOverload instanceof Boolean)) {
                errors.put("transfer.return_on_donor_overload", "Выберите логическое значение.");
            }
            Object destinationReserve = transfer.get("destination_reserve_vehicles");
            if (destinationReserve != null && (!isWholeInteger(destinationReserve) || ((Number) destinationReserve).longValue() < 0)) {
                errors.put("transfer.destination_reserve_vehicles", "Введите неотрицательное целое число.");
            }
        }
    }

    private static boolean isWholeInteger(Object value) {
        return value instanceof Integer || value instanceof Long || value instanceof java.math.BigInteger;
    }

    private static boolean isFiniteNumber(Object value) {
        return value instanceof Number n && Double.isFinite(n.doubleValue());
    }

    static void fieldErrors(Map<String, Object> errors) {
        throw new ApiException(422, "422", "Некорректные параметры сценария", obj("field_errors", errors));
    }
}
