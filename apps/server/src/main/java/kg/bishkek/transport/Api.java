package kg.bishkek.transport;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.dao.DataAccessException;
import org.springframework.http.*;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.*;

import static kg.bishkek.transport.Json.*;

@RestController
@RequestMapping("/api/v1")
class Api {
    private final Catalog db;
    private final Runs runs;
    private final Workspace workspace;
    private final Experiments experiments;

    Api(Catalog db, Runs runs, Workspace workspace, Experiments experiments) {
        this.db = db;
        this.runs = runs;
        this.workspace = workspace;
        this.experiments = experiments;
    }

    @GetMapping("/health")
    Map<String, Object> health() {
        try {
            db.row("select 1");
            return obj("status", "ok", "database", "ok");
        } catch (DataAccessException error) {
            return obj("status", "degraded", "database", "unavailable");
        }
    }

    @GetMapping("/network")
    Map<String, Object> network() { return db.network(); }

    @GetMapping("/scenarios")
    Map<String, Object> scenarios() { return db.scenarios(); }

    @PostMapping(value = "/session", consumes = MediaType.APPLICATION_JSON_VALUE)
    ResponseEntity<Map<String, Object>> login(@RequestBody Map<String, Object> body, HttpServletRequest request) {
        String username = string(body, "username", 0, 32);
        String password = string(body, "password", 0, 256);
        var cookie = workspace.login(username, password, request);
        return ResponseEntity.ok().header(HttpHeaders.SET_COOKIE, cookie.toString()).cacheControl(CacheControl.noStore())
                .body(Workspace.identity(username));
    }

    @GetMapping("/session")
    ResponseEntity<Map<String, Object>> session(Authentication user) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(Workspace.identity(user.getName()));
    }

    @DeleteMapping("/session")
    ResponseEntity<Void> logout(HttpServletRequest request) {
        return ResponseEntity.noContent().header(HttpHeaders.SET_COOKIE, workspace.logout(request).toString())
                .cacheControl(CacheControl.noStore()).build();
    }

    @PutMapping("/driver-assignments/{vehicle}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void assign(@PathVariable String vehicle, @RequestBody Map<String, Object> body) {
        workspace.assign(vehicle, string(body, "run_id", 1, 80));
    }

    @GetMapping("/driver/snapshot")
    Map<String, Object> driver(Authentication user) { return workspace.snapshot(user.getName()); }

    @GetMapping("/runs")
    Map<String, Object> catalog(@RequestParam(name = "scenario_id", required = false) String scenario,
                                @RequestParam(name = "status", required = false) String status,
                                @RequestParam(name = "run_mode", required = false) String mode,
                                @RequestParam(required = false) String after,
                                @RequestParam(defaultValue = "20") String limit) {
        if (status != null && !Set.of("created", "running", "paused", "completed", "failed").contains(status)) {
            throw ApiException.invalid("query.status");
        }
        if (mode != null && !Set.of("manual", "automatic").contains(mode)) throw ApiException.invalid("query.run_mode");
        return runs.page(scenario, status, mode, after, (int) queryLong(limit, "limit", 1, 100));
    }

    @PostMapping("/runs")
    @ResponseStatus(HttpStatus.CREATED)
    Map<String, Object> create(@RequestBody Map<String, Object> body) {
        var input = inputs(body);
        input.put("policy", choice(body, "policy", LiveRun.POLICIES));
        if (body.containsKey("run_mode")) choice(body, "run_mode", List.of("manual"));
        return runs.create(input, null);
    }

    @GetMapping("/runs/{run}")
    Map<String, Object> read(@PathVariable String run) { return Runs.metadata(runs.required(run, false)); }

    @GetMapping("/runs/{run}/demand-estimates")
    Object estimates(@PathVariable String run) {
        return Objects.requireNonNullElse(runs.required(run, false).get("demand_estimates"), List.of());
    }

    @PostMapping("/runs/{run}/advance")
    Map<String, Object> advance(@PathVariable String run, @RequestBody Map<String, Object> body) {
        long seconds = bodyLong(body, "simulation_seconds");
        if (seconds < 1 || seconds > 3600) throw ApiException.invalid("body.simulation_seconds");
        return runs.advance(run, (int) seconds, false);
    }

    @PostMapping("/runs/{run}/control")
    Map<String, Object> control(@PathVariable String run, @RequestBody Map<String, Object> body) {
        String action = choice(body, "action", List.of("run", "pause", "resume"));
        Object speed = body.get("speed");
        if (speed != null) {
            try {
                speed = Double.parseDouble(speed.toString());
            } catch (NumberFormatException error) {
                throw ApiException.invalid("body.speed");
            }
            if (!(speed instanceof Double value && value > 0 && value <= 100)) throw ApiException.invalid("body.speed");
        }
        return runs.control(run, obj("action", action, "speed", speed));
    }

    @GetMapping("/runs/{run}/snapshot")
    Map<String, Object> snapshot(@PathVariable String run) { return runs.snapshot(run); }

    @GetMapping("/runs/{run}/recommendations")
    Map<String, Object> recommendations(@PathVariable String run) { return runs.recommendations(run); }

    @PostMapping("/runs/{run}/decisions")
    @ResponseStatus(HttpStatus.CREATED)
    Map<String, Object> decide(@PathVariable String run, @RequestHeader(name = "Idempotency-Key", required = false) String key,
                               @RequestBody Map<String, Object> body) {
        String actor = string(body, "actor", 0, Integer.MAX_VALUE);
        if (actor.length() > 200) throw new ApiException(422, "Проверьте ключ идемпотентности и имя диспетчера: максимум 200 символов");
        key(key, "Проверьте ключ идемпотентности и имя диспетчера: максимум 200 символов");
        Object reason = body.get("reason");
        if (reason != null && !(reason instanceof String)) throw ApiException.invalid("body.reason");
        return runs.decide(run, key, obj("recommendation_id", string(body, "recommendation_id", 0, Integer.MAX_VALUE),
                "choice", choice(body, "choice", List.of("accept", "reject")), "actor", actor, "reason", reason));
    }

    @PostMapping("/runs/{run}/driver-commands")
    @ResponseStatus(HttpStatus.CREATED)
    Map<String, Object> command(@PathVariable String run, @RequestBody Map<String, Object> body) {
        return runs.send(run, obj("kind", choice(body, "kind", List.of("HOLD", "TRANSFER", "RETURN_TRANSFER")),
                "vehicle_id", string(body, "vehicle_id", 1, 80), "trip_id", string(body, "trip_id", 1, 100),
                "stop_id", string(body, "stop_id", 1, 80)));
    }

    @PutMapping("/runs/{run}/driver-commands/{decision}/receipt/{vehicle}")
    Map<String, Object> acknowledge(Authentication user, @PathVariable String run, @PathVariable String decision,
                                    @PathVariable String vehicle) {
        return workspace.acknowledge(user.getName(), run, decision, vehicle);
    }

    @GetMapping("/runs/{run}/events")
    Map<String, Object> events(@PathVariable String run, @RequestParam(defaultValue = "0") String after,
                               @RequestParam(defaultValue = "100") String limit) {
        if (after.matches("[0-9]+") && new java.math.BigInteger(after).bitLength() > 63) {
            throw new ApiException(422, "Курсор журнала превышает допустимый диапазон");
        }
        return runs.events(run, queryLong(after, "after", 0, Long.MAX_VALUE), (int) queryLong(limit, "limit", 1, 500));
    }

    @GetMapping(value = "/runs/{run}/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    ResponseEntity<StreamingResponseBody> stream(@PathVariable String run,
            @RequestHeader(name = "Last-Event-ID", defaultValue = "0") String cursor) {
        long after;
        try {
            after = Long.parseLong(cursor);
            if (after < 0) throw new NumberFormatException();
        } catch (NumberFormatException error) {
            throw new ApiException(422, "Last-Event-ID должен быть неотрицательным 64-битным целым числом");
        }
        runs.required(run, false);
        return ResponseEntity.ok().contentType(MediaType.TEXT_EVENT_STREAM).cacheControl(CacheControl.noCache())
                .header("X-Accel-Buffering", "no").body(output -> {
                    long position = after;
                    int idle = 0;
                    try {
                        output.flush();
                        while (!Thread.currentThread().isInterrupted()) {
                            boolean terminal = LiveRun.TERMINAL.contains(runs.required(run, false).get("status"));
                            var page = runs.events(run, position, 100);
                            var items = Json.<List<Map<String, Object>>>get(page, "items");
                            for (var event : items) {
                                position = ((Number) event.get("sequence")).longValue();
                                output.write(("id: " + position + "\nevent: run_event\ndata: " + encode(event) + "\n\n")
                                        .getBytes(StandardCharsets.UTF_8));
                            }
                            if (!items.isEmpty()) output.flush();
                            if (page.get("next_after") != null) continue;
                            if (terminal) break;
                            idle = items.isEmpty() ? idle + 1 : 0;
                            if (idle >= 15) {
                                output.write(": keep-alive\n\n".getBytes(StandardCharsets.UTF_8));
                                output.flush();
                                idle = 0;
                            }
                            Thread.sleep(1000);
                        }
                    } catch (InterruptedException error) {
                        Thread.currentThread().interrupt();
                    } catch (IOException disconnect) {
                        // EventSource reconnects with the last delivered sequence.
                    }
                });
    }

    @PostMapping("/experiment-groups")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Map<String, Object> experiment(@RequestHeader(name = "Idempotency-Key", required = false) String key,
                                   @RequestBody Map<String, Object> body) {
        key(key, "Недопустимый ключ идемпотентности");
        return experiments.create(key, inputs(body));
    }

    @GetMapping("/experiment-groups/{group}")
    Map<String, Object> experiment(@PathVariable String group) { return experiments.describe(group); }

    @PostMapping("/experiment-groups/{group}/resume")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Map<String, Object> resume(@PathVariable String group) { return experiments.resume(group); }

    @GetMapping("/experiment-groups/{group}/export")
    ResponseEntity<Map<String, Object>> experimentExport(@PathVariable String group) {
        var comparison = Json.<Map<String, Object>>get(experiments.describe(group), "comparison");
        if (comparison == null) throw new ApiException(409, "Сравнение доступно после завершения эксперимента");
        return attachment(HttpStatus.OK, "comparison-" + comparison.get("id"), comparison);
    }

    @GetMapping("/runs/{run}/metrics")
    ResponseEntity<Map<String, Object>> metrics(@PathVariable String run) {
        return attachment(HttpStatus.OK, "run-" + run, runs.metrics(run));
    }

    @PostMapping("/comparisons")
    ResponseEntity<Map<String, Object>> compare(@RequestBody Map<String, Object> body) {
        if (!(body.get("run_ids") instanceof List<?> ids) || ids.size() < 2
                || ids.stream().anyMatch(id -> !(id instanceof String))) throw ApiException.invalid("body.run_ids");
        var result = runs.comparison(ids.stream().map(String.class::cast).toList());
        return attachment(HttpStatus.CREATED, "comparison-" + result.get("id"), result);
    }

    private static ResponseEntity<Map<String, Object>> attachment(HttpStatus status, String filename, Map<String, Object> body) {
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON)
                .header(HttpHeaders.CONTENT_DISPOSITION, ContentDisposition.attachment().filename(filename + ".json").build().toString())
                .body(body);
    }

    private static Map<String, Object> inputs(Map<String, Object> body) {
        String scenario = string(body, "scenario_id", 0, Integer.MAX_VALUE);
        long seed;
        if (body.get("seed") instanceof java.math.BigInteger) {
            ScenarioInputs.fieldErrors(obj("seed", "Seed должен быть целым 64-битным числом."));
        }
        seed = bodyLong(body, "seed");
        if (body.containsKey("overrides") && !(body.get("overrides") instanceof Map<?, ?>)) {
            throw ApiException.invalid("body.overrides");
        }
        return obj("scenario_id", scenario, "seed", seed, "overrides", body.getOrDefault("overrides", Map.of()));
    }

    private static String string(Map<String, Object> body, String field, int min, int max) {
        if (!(body.get(field) instanceof String value)) throw ApiException.invalid("body." + field);
        int size = value.codePointCount(0, value.length());
        if (size < min || size > max) throw ApiException.invalid("body." + field);
        return value;
    }

    private static String choice(Map<String, Object> body, String field, List<String> options) {
        String value = string(body, field, 0, Integer.MAX_VALUE);
        if (!options.contains(value)) throw ApiException.invalid("body." + field);
        return value;
    }

    private static long bodyLong(Map<String, Object> body, String field) {
        Object value = body.get(field);
        if (value == null) throw ApiException.invalid("body." + field);
        try {
            return new java.math.BigDecimal(value.toString()).longValueExact();
        } catch (NumberFormatException | ArithmeticException error) {
            throw ApiException.invalid("body." + field);
        }
    }

    private static long queryLong(String raw, String field, long min, long max) {
        try {
            long value = Long.parseLong(raw);
            if (value < min || value > max) throw new NumberFormatException();
            return value;
        } catch (NumberFormatException error) {
            throw ApiException.invalid("query." + field);
        }
    }

    private static void key(String key, String message) {
        if (key == null) throw ApiException.invalid("header.Idempotency-Key");
        if (key.isBlank() || key.length() > 200) throw new ApiException(422, message);
    }
}
