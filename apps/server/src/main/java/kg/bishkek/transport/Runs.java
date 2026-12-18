package kg.bishkek.transport;

import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.*;
import java.util.function.Function;

import static kg.bishkek.transport.Json.*;

@Service
class Runs {
    private static final Set<String> MODELS = Set.of("a5-v1", "a6-v1", "a8-v1");
    private final Catalog db;
    private final TransactionTemplate transactions;
    private final Map<String, LiveRun> cache = new LinkedHashMap<>(32, 0.75f, true);

    Runs(Catalog db, TransactionTemplate transactions) {
        this.db = db;
        this.transactions = transactions;
    }

    Map<String, Object> required(String id, boolean lock) {
        var row = db.row("select * from runs where id=?" + (lock ? " for update" : ""), id);
        if (row == null) throw new ApiException(404, "Прогон не найден");
        return row;
    }

    static Map<String, Object> metadata(Map<String, Object> row) {
        var parameters = Json.<Map<String, Object>>get(row, "parameters");
        var config = Json.<Map<String, Object>>get(parameters, "config");
        return obj("run_mode", row.get("run_mode"), "executed_policy", row.get("executed_policy"),
                "observation_mode", config.getOrDefault("observation_mode", "door"), "fare_miss_rate",
                config.getOrDefault("fare_miss_rate", 0.0), "id", row.get("id"), "scenario_id", row.get("scenario_id"),
                "policy", row.get("policy"), "seed", row.get("seed"), "status", row.get("status"),
                "created_at", row.get("created_at"), "simulation_time", row.get("simulation_time"),
                "model_version", row.get("model_version"), "config_version", row.get("config_version"),
                "manifest_hash", row.get("manifest_hash"), "overrides", parameters.get("overrides"), "speed", row.get("speed"));
    }

    Map<String, Object> create(Map<String, Object> body, String group) {
        return transactions.execute(status -> {
            String scenario = get(body, "scenario_id");
            String policy = get(body, "policy");
            var parameters = db.runInputs(scenario, get(body, "overrides"));
            var config = Json.<Map<String, Object>>get(parameters, "config");
            String mode = group == null ? "manual" : "automatic";
            String id = UUID.randomUUID().toString();
            String version = get(config, "version");
            String configVersion = version.substring(0, Math.min(40, version.length())) + "-" +
                    ((String) parameters.get("input_hash")).substring(0, 24);
            var row = obj("id", id, "scenario_id", scenario, "policy", policy, "seed", body.get("seed"),
                    "status", "created", "created_at", Instant.now().toString(), "model_version",
                    "door".equals(config.getOrDefault("observation_mode", "door")) ? "a6-v1" : "a8-v1",
                    "config_version", configVersion, "run_mode", mode, "executed_policy", group == null ? null : policy,
                    "parameters", parameters);
            LiveRun run;
            try {
                run = new LiveRun(row);
            } catch (IllegalArgumentException error) {
                throw new ApiException(409, "Геометрия направления не согласована с остановками");
            }
            db.update("""
                    insert into runs(id,scenario_id,policy,seed,status,created_at,simulation_time,model_version,config_version,
                    manifest_hash,parameters,speed,run_mode,executed_policy,experiment_group_id)
                    values(?,?,?,?,?,?,?,?,?,?,cast(? as json),?,?,?,?)
                    """, id, scenario, policy, body.get("seed"), "created", date(row.get("created_at")), date(time(0)),
                    row.get("model_version"), configVersion, run.metadata.get("manifest_hash"), encode(parameters), 1.0,
                    mode, row.get("executed_policy"), group);
            persistJournal(run, 0);
            remember(run);
            return new LinkedHashMap<>(run.metadata);
        });
    }

    private LiveRun locked(Map<String, Object> row) {
        if (!MODELS.contains(row.get("model_version"))) throw new ApiException(409, "Версия модели прогона недоступна");
        var stored = Json.<Map<String, Object>>get(row, "parameters");
        var operations = Json.<List<Map<String, Object>>>get(stored, "operations");
        LiveRun run;
        synchronized (cache) {
            run = cache.remove(row.get("id"));
        }
        if (run != null && run.operations.size() == operations.size()) return run;
        return LiveRun.restore(row);
    }

    private void remember(LiveRun run) {
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override public void afterCommit() {
                synchronized (cache) {
                    var existing = cache.get(run.id);
                    if (existing == null || existing.operations.size() <= run.operations.size()) cache.put(run.id, run);
                    if (cache.size() > 16) cache.remove(cache.keySet().iterator().next());
                }
            }
        });
    }

    Map<String, Object> snapshot(String id) {
        return transactions.execute(status -> {
            var run = locked(required(id, true));
            var snapshot = run.snapshot();
            remember(run);
            return snapshot;
        });
    }

    Map<String, Object> recommendations(String id) {
        var run = LiveRun.restore(required(id, false));
        return obj("items", run.recommendations());
    }

    Map<String, Object> advance(String id, int seconds, boolean automatic) {
        try {
            return mutate(id, obj("action", "advance", "seconds", seconds), run -> {
                if (automatic != run.automatic()) throw new ApiException(409, "Автоматический прогон управляется экспериментом");
                if (automatic && run.terminal()) return null;
                run.advance(seconds);
                return automatic ? null : run.snapshot();
            });
        } catch (ApiException error) {
            throw error;
        } catch (RuntimeException error) {
            if (error instanceof org.springframework.dao.DataAccessException) throw error;
            LoggerFactory.getLogger(Runs.class).error("Simulation failed for {}", id, error);
            mutate(id, obj("action", "fail"), run -> {
                if (!run.terminal()) run.fail();
                return null;
            });
            throw new ApiException(500, "Ошибка симуляции. Прогон завершился с ошибкой");
        }
    }

    Map<String, Object> control(String id, Map<String, Object> body) {
        return mutate(id, obj("action", "control", "body", body), run -> {
            if (run.automatic()) throw new ApiException(409, "Автоматический прогон управляется экспериментом");
            run.control(body);
            return new LinkedHashMap<>(run.metadata);
        });
    }

    Map<String, Object> decide(String id, String key, Map<String, Object> body) {
        return mutate(id, obj("action", "decide", "key", key, "body", body), run -> {
            if (run.automatic()) throw new ApiException(409, "Решения автоматического прогона принимает политика");
            return run.decide(key, body);
        });
    }

    Map<String, Object> send(String id, Map<String, Object> body) {
        return mutate(id, obj("action", "send_command", "body", body), run -> run.send(body));
    }

    Map<String, Object> acknowledge(String id, String decision, String bus) {
        return mutate(id, obj("action", "acknowledge", "decision_id", decision, "vehicle_id", bus),
                run -> run.dispatch.acknowledge(decision, bus));
    }

    private <T> T mutate(String id, Map<String, Object> operation, Function<LiveRun, T> apply) {
        return transactions.execute(status -> {
            var row = required(id, true);
            var run = locked(row);
            int after = run.journal.size();
            String initial = run.status();
            Object speed = run.metadata.get("speed");
            int time = run.main.second;
            T result = apply.apply(run);
            if (run.journal.size() != after || !Objects.equals(speed, run.metadata.get("speed")) || time != run.main.second) {
                run.operations.add(operation);
                run.parameters.put("operations", run.operations);
                Object demand = row.get("demand_estimates");
                if ("advance".equals(operation.get("action"))) demand = demand(run, demand);
                db.update("""
                        update runs set status=?,simulation_time=?,speed=?,parameters=cast(? as json),
                        demand_estimates=cast(? as json) where id=?
                        """, run.status(), date(run.metadata.get("simulation_time")), run.metadata.get("speed"),
                        encode(run.parameters), encode(demand), id);
                persistJournal(run, after);
                if (!"completed".equals(initial) && "completed".equals(run.status())) {
                    persistMetrics(run.metrics(Instant.now().toString()));
                }
            }
            remember(run);
            return result;
        });
    }

    private static List<Map<String, Object>> demand(LiveRun run, Object stored) {
        var current = new LinkedHashMap<String, Map<String, Object>>();
        if (stored instanceof List<?> values) {
            for (Object value : values) {
                @SuppressWarnings("unchecked") var item = (Map<String, Object>) value;
                current.put(get(item, "stop_id"), item);
            }
        }
        for (var item : run.main.observations.demand()) {
            var value = Json.<Map<String, Object>>get(item, "passengers_per_hour");
            if (value.get("value") != null && !Boolean.TRUE.equals(value.get("censored"))) {
                current.put(get(item, "stop_id"), item);
            }
        }
        return List.copyOf(current.values());
    }

    private void persistJournal(LiveRun run, int after) {
        var recommendations = new LinkedHashSet<String>();
        var decisions = new LinkedHashSet<String>();
        var newEvents = run.journal.subList(after, run.journal.size());
        var batch = new ArrayList<Object[]>();
        for (var event : newEvents) {
            var payload = Json.<Map<String, Object>>get(event, "payload");
            String kind = get(event, "kind");
            if (kind.startsWith("RECOMMENDATION_") || kind.equals("DECISION_RECORDED")) {
                recommendations.add(get(payload, "recommendation_id"));
            }
            if (Set.of("DECISION_RECORDED", "DECISION_EXECUTION").contains(kind)) decisions.add(get(payload, "decision_id"));
            batch.add(new Object[]{run.id, event.get("sequence"), date(event.get("occurred_at")), kind, encode(payload)});
        }
        db.batch("insert into run_events(run_id,sequence,occurred_at,kind,payload) values(?,?,?,?,cast(? as json))", batch);
        for (String id : recommendations) {
            var item = run.dispatch.options.get(id).dto();
            db.update("""
                    insert into recommendations(id,run_id,kind,status,reason,evidence_ids,forecast,constraints,
                    unavailable_reason,calculation_version,expires_at)
                    values(?,?,?,?,?,cast(? as json),cast(? as json),cast(? as json),?,?,?)
                    on conflict (id) do update set status=excluded.status
                    """, id, run.id, item.get("kind"), item.get("status"), item.get("reason"),
                    encode(item.get("evidence_ids")), encode(item.get("forecast")), encode(item.get("constraints")),
                    item.get("unavailable_reason"), item.get("calculation_version"), date(item.get("expires_at")));
        }
        run.dispatch.decisions.forEach((key, entry) -> {
            var item = entry.current();
            if (!decisions.contains(item.get("id"))) return;
            var command = run.dispatch.options.get(item.get("recommendation_id")).command();
            var detail = command == null ? null : obj("kind", command.kind(), "vehicle_id", command.vehicle(),
                    "stop_id", command.stop(), "trip_id", command.trip(), "seconds", command.seconds(),
                    "source_route_id", command.source(), "destination_route_id", command.destination());
            db.update("""
                    insert into decisions(id,run_id,recommendation_id,idempotency_key,choice,reason,actor,decided_at,
                    command,execution_status) values(?,?,?,?,?,?,?,?,cast(? as json),?)
                    on conflict (id) do update set execution_status=excluded.execution_status
                    """, item.get("id"), run.id, item.get("recommendation_id"), key, item.get("choice"), item.get("reason"),
                    item.get("actor"), date(item.get("decided_at")), encode(detail), item.get("execution_status"));
        });
    }

    private void persistMetrics(Map<String, Object> metrics) {
        db.update("""
                insert into run_metrics(run_id,completed_at,mean_wait_minutes,p90_wait_minutes,missed_first_boarding_ratio,
                passenger_wait_minutes,overloaded_trip_count,mean_headway_minutes,p95_headway_minutes,bus_hours,
                decision_rejection_count) values(?,?,?,?,?,?,?,?,?,?,?)
                """, metrics.get("run_id"), date(metrics.get("completed_at")), metrics.get("mean_wait_minutes"),
                metrics.get("p90_wait_minutes"), metrics.get("missed_first_boarding_ratio"), metrics.get("passenger_wait_minutes"),
                metrics.get("overloaded_trip_count"), metrics.get("mean_headway_minutes"), metrics.get("p95_headway_minutes"),
                metrics.get("bus_hours"), metrics.get("decision_rejection_count"));
    }

    Map<String, Object> events(String id, long after, int limit) {
        required(id, false);
        var rows = db.rows("""
                select run_id,sequence,occurred_at,kind,payload from run_events
                where run_id=? and sequence>? order by sequence limit ?
                """, id, after, limit + 1);
        var items = rows.subList(0, Math.min(rows.size(), limit));
        return obj("items", items, "next_after", rows.size() > limit ? items.getLast().get("sequence") : null);
    }

    Map<String, Object> metrics(String id) {
        var run = required(id, false);
        var result = db.row("select * from run_metrics where run_id=?", id);
        if (!"completed".equals(run.get("status")) || result == null) {
            throw new ApiException(409, "Метрики доступны после завершения прогона");
        }
        return result;
    }

    Map<String, Object> page(String scenario, String status, String mode, String after, int limit) {
        StringBuilder sql = new StringBuilder("""
                select id,scenario_id,policy,seed,status,run_mode,created_at,manifest_hash,experiment_group_id from runs where true
                """);
        var args = new ArrayList<>();
        filter(sql, args, "scenario_id", scenario);
        filter(sql, args, "status", status);
        filter(sql, args, "run_mode", mode);
        if (after != null) {
            var cursor = db.row("select created_at from runs where id=?", after);
            if (cursor == null) throw new ApiException(422, "Неизвестный курсор каталога");
            sql.append(" and (created_at,id)<(?,?)");
            args.add(date(cursor.get("created_at")));
            args.add(after);
        }
        sql.append(" order by created_at desc,id desc limit ?");
        args.add(limit + 1);
        var rows = db.rows(sql.toString(), args.toArray());
        var items = rows.subList(0, Math.min(rows.size(), limit));
        return obj("items", items, "next_after", rows.size() > limit ? items.getLast().get("id") : null);
    }

    private static void filter(StringBuilder sql, List<Object> args, String field, String value) {
        if (value != null) {
            sql.append(" and ").append(field).append("=?");
            args.add(value);
        }
    }

    Map<String, Object> comparison(List<String> ids) {
        return transactions.execute(status -> {
            if (ids.size() != 3 || new HashSet<>(ids).size() != 3) {
                throw new ApiException(422, "Для сравнения нужны три разных прогона");
            }
            var records = ids.stream().map(id -> required(id, false)).toList();
            var metrics = ids.stream().map(this::metrics).toList();
            var first = records.getFirst();
            for (var record : records) {
                for (String key : List.of("scenario_id", "seed", "manifest_hash", "model_version", "run_mode")) {
                    if (record.get(key) == null || !Objects.equals(record.get(key), first.get(key))) {
                        throw new ApiException(409, "Для сравнения должны совпадать сценарий, seed, manifest_hash и версия модели");
                    }
                }
            }
            if (records.stream().map(row -> row.get("policy")).distinct().count() != 3) {
                throw new ApiException(409, "Нужен один прогон каждой политики: FIXED, HEADWAY и CAPACITY_AWARE");
            }
            String id = UUID.randomUUID().toString();
            db.update("insert into comparisons(id,scenario_id,seed,manifest_hash,created_at) values(?,?,?,?,?)", id,
                    first.get("scenario_id"), first.get("seed"), first.get("manifest_hash"), OffsetDateTime.now());
            for (String run : ids) db.update("insert into comparison_runs(comparison_id,run_id) values(?,?)", id, run);
            return obj("id", id, "scenario_id", first.get("scenario_id"), "seed", first.get("seed"), "manifest_hash",
                    first.get("manifest_hash"), "comparable", true, "runs", metrics, "run_mode", first.get("run_mode"), "warning", null);
        });
    }

    private static OffsetDateTime date(Object value) {
        return value == null ? null : OffsetDateTime.parse(value.toString());
    }
}
