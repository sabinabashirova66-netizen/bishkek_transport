package kg.bishkek.transport;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.core.env.Environment;
import org.springframework.http.ResponseCookie;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.*;

import static kg.bishkek.transport.Json.*;

@Service
final class Workspace {
    static final String COOKIE = "akzhar_session";
    static final Map<String, String> DRIVERS = Map.of("driver-01", "bus-01", "driver-02", "bus-02");
    private static final Map<String, String> SETTINGS = Map.of("dispatcher", "AKZHAR_DISPATCHER_PASSWORD",
            "driver-01", "AKZHAR_DRIVER_01_PASSWORD", "driver-02", "AKZHAR_DRIVER_02_PASSWORD");
    private static final Duration TTL = Duration.ofHours(12);
    private static final SecureRandom RANDOM = new SecureRandom();
    private final Catalog db;
    private final Runs runs;
    private final Environment env;
    private final TransactionTemplate transactions;

    Workspace(Catalog db, Runs runs, Environment env, TransactionTemplate transactions) {
        this.db = db;
        this.runs = runs;
        this.env = env;
        this.transactions = transactions;
    }

    static String role(String username) {
        return DRIVERS.containsKey(username) ? "driver" : "dispatcher";
    }

    static Map<String, Object> identity(String username) {
        return obj("username", username, "role", role(username));
    }

    static String token(HttpServletRequest request) {
        if (request.getCookies() == null) return null;
        for (var cookie : request.getCookies()) {
            if (COOKIE.equals(cookie.getName())) return cookie.getValue();
        }
        return null;
    }

    String username(String token) {
        if (token == null) return null;
        var account = db.row("select username from workspace_sessions where token_hash=? and expires_at>now()", sha256(token));
        if (account == null) return null;
        String username = get(account, "username");
        return SETTINGS.containsKey(username) ? username : null;
    }

    ResponseCookie login(String username, String password, HttpServletRequest request) {
        String setting = SETTINGS.get(username);
        String expected = setting == null ? null : env.getProperty(setting);
        if (expected == null || expected.isEmpty() || !MessageDigest.isEqual(
                password.getBytes(StandardCharsets.UTF_8), expected.getBytes(StandardCharsets.UTF_8))) {
            throw new ApiException(401, "Неверный логин или пароль");
        }
        byte[] secret = new byte[32];
        RANDOM.nextBytes(secret);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(secret);
        transactions.executeWithoutResult(status -> {
            db.update("delete from workspace_sessions where expires_at<=now()");
            revoke(token(request));
            db.update("insert into workspace_sessions(token_hash,username,expires_at) values(?,?,?)", sha256(token),
                    username, OffsetDateTime.now().plus(TTL));
        });
        return cookie(token, TTL, request);
    }

    ResponseCookie logout(HttpServletRequest request) {
        revoke(token(request));
        return cookie("", Duration.ZERO, request);
    }

    private void revoke(String token) {
        if (token != null) db.update("delete from workspace_sessions where token_hash=?", sha256(token));
    }

    private ResponseCookie cookie(String token, Duration age, HttpServletRequest request) {
        return ResponseCookie.from(COOKIE, token).maxAge(age).path("/api/v1").httpOnly(true).sameSite("Strict")
                .secure(request.isSecure() || "1".equals(env.getProperty("AKZHAR_SECURE_COOKIE"))).build();
    }

    void assign(String bus, String run) {
        String username = DRIVERS.entrySet().stream().filter(entry -> entry.getValue().equals(bus))
                .map(Map.Entry::getKey).findFirst().orElseThrow(() -> new ApiException(409,
                        "Для автобуса нет учебной учётной записи водителя"));
        var vehicles = Json.<List<Map<String, Object>>>get(runs.snapshot(run), "vehicles");
        if (vehicles.stream().noneMatch(vehicle -> bus.equals(vehicle.get("vehicle_id")))) {
            throw new ApiException(409, "Автобуса нет в этом прогоне");
        }
        db.update("""
                insert into driver_assignments(username,run_id) values(?,?)
                on conflict(username) do update set run_id=excluded.run_id
                """, username, run);
    }

    Map<String, Object> snapshot(String username) {
        String bus = DRIVERS.get(username);
        var assignment = db.row("select run_id from driver_assignments where username=?", username);
        if (assignment == null) {
            return obj("vehicle_id", bus, "run_id", null, "status", null, "route_id", null, "vehicle", null,
                    "peers", List.of(), "commands", List.of());
        }
        var snapshot = runs.snapshot(get(assignment, "run_id"));
        var vehicles = Json.<List<Map<String, Object>>>get(snapshot, "vehicles");
        var vehicle = vehicles.stream().filter(item -> bus.equals(item.get("vehicle_id"))).findFirst().orElse(null);
        String route = vehicle != null && vehicle.get("route_id") != null ? get(vehicle, "route_id") : get(snapshot, "route_id");
        var peers = vehicles.stream().filter(item -> !bus.equals(item.get("vehicle_id")) && item.get("position") != null
                && route.equals(item.get("route_id") == null ? snapshot.get("route_id") : item.get("route_id")))
                .map(item -> obj("vehicle_id", item.get("vehicle_id"), "position", item.get("position"),
                        "position_quality", item.get("position_quality"))).toList();
        var commands = Json.<List<Map<String, Object>>>get(snapshot, "driver_commands").stream()
                .filter(item -> bus.equals(item.get("vehicle_id"))).toList();
        return obj("vehicle_id", bus, "run_id", snapshot.get("run_id"), "status", snapshot.get("status"),
                "route_id", route, "vehicle", vehicle, "peers", peers, "commands", commands);
    }

    Map<String, Object> acknowledge(String username, String run, String decision, String bus) {
        if (!bus.equals(DRIVERS.get(username))) throw forbidden();
        return transactions.execute(status -> {
            var assignment = db.row("select run_id from driver_assignments where username=? for update", username);
            if (assignment == null || !run.equals(assignment.get("run_id"))) throw forbidden();
            return runs.acknowledge(run, decision, bus);
        });
    }

    private ApiException forbidden() {
        return new ApiException(403, "Команда недоступна для вашего назначения");
    }
}
