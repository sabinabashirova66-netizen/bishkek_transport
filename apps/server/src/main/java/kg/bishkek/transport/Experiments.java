package kg.bishkek.transport;

import jakarta.annotation.PreDestroy;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;

import static kg.bishkek.transport.Json.*;

@Service
final class Experiments {
    private static final String NAMESPACE_URL = "6ba7b811-9dad-11d1-80b4-00c04fd430c8";
    private final Catalog db;
    private final Runs runs;
    private final TransactionTemplate tx;
    private final Set<String> active = ConcurrentHashMap.newKeySet();
    private final java.util.concurrent.ExecutorService workers = Executors.newVirtualThreadPerTaskExecutor();

    Experiments(Catalog db, Runs runs, TransactionTemplate tx) {
        this.db = db;
        this.runs = runs;
        this.tx = tx;
    }

    Map<String, Object> create(String key, Map<String, Object> inputs) {
        String id = uuid5(NAMESPACE_URL, "akzhar:experiment:" + key);
        tx.executeWithoutResult(status -> {
            db.update("""
                    insert into experiment_groups(id,request_key,inputs,run_ids)
                    values(?,?,cast(? as json),'[]') on conflict(id) do nothing
                    """, id, key, encode(inputs));
            var group = group(id, true);
            if (!sorted(inputs).equals(sorted(group.get("inputs")))) {
                throw new ApiException(409, "Ключ уже использован для другого эксперимента");
            }
            if (Json.<List<String>>get(group, "run_ids").isEmpty()) {
                var ids = new ArrayList<String>();
                String manifest = null;
                for (String policy : LiveRun.POLICIES) {
                    var request = new LinkedHashMap<>(inputs);
                    request.put("policy", policy);
                    var run = runs.create(request, id);
                    if (manifest != null && !manifest.equals(run.get("manifest_hash"))) {
                        throw new ApiException(409, "Входы эксперимента изменились при создании прогонов");
                    }
                    manifest = get(run, "manifest_hash");
                    ids.add(get(run, "id"));
                }
                db.update("update experiment_groups set run_ids=cast(? as json) where id=?", encode(ids), id);
            }
        });
        return resume(id);
    }

    Map<String, Object> describe(String id) {
        var group = group(id, false);
        var records = Json.<List<String>>get(group, "run_ids").stream().map(run -> runs.required(run, false)).toList();
        String status;
        if (group.get("comparison") != null) status = "completed";
        else if (records.stream().anyMatch(run -> "failed".equals(run.get("status")))) status = "failed";
        else if (records.stream().allMatch(run -> "created".equals(run.get("status")))) status = "created";
        else status = "running";
        return obj("id", id, "inputs", group.get("inputs"), "manifest_hash", records.getFirst().get("manifest_hash"),
                "status", status, "comparison", group.get("comparison"), "runs", records.stream().map(run ->
                        obj("run_id", run.get("id"), "policy", run.get("policy"), "status", run.get("status"),
                                "simulation_seconds", run.get("simulation_time") == null ? 0 : second(run, "simulation_time"),
                                "duration_seconds", Simulation.DURATION)).toList());
    }

    Map<String, Object> resume(String id) {
        var result = describe(id);
        if (Set.of("created", "running").contains(result.get("status")) && active.add(id)) {
            workers.submit(() -> {
                try {
                    execute(id);
                } catch (RuntimeException error) {
                    LoggerFactory.getLogger(Experiments.class).error("Experiment {} interrupted", id, error);
                } finally {
                    active.remove(id);
                }
            });
        }
        return result;
    }

    private Map<String, Object> group(String id, boolean lock) {
        var group = db.row("select * from experiment_groups where id=?" + (lock ? " for update" : ""), id);
        if (group == null) throw new ApiException(404, "Группа эксперимента не найдена");
        return group;
    }

    private void execute(String id) {
        var ids = Json.<List<String>>get(group(id, false), "run_ids");
        for (String run : ids) {
            while (!Thread.currentThread().isInterrupted()) {
                String status = get(runs.required(run, false), "status");
                if (status.equals("failed")) return;
                if (status.equals("completed")) break;
                runs.advance(run, 60, true);
            }
        }
        if (Thread.currentThread().isInterrupted()) return;
        tx.executeWithoutResult(status -> {
            if (group(id, true).get("comparison") == null) {
                var comparison = runs.comparison(ids);
                db.update("update experiment_groups set comparison=cast(? as json) where id=?", encode(comparison), id);
            }
        });
    }

    @PreDestroy
    void shutdown() {
        workers.shutdownNow();
    }
}
