package kg.bishkek.transport;

import java.util.Map;

final class ApiException extends RuntimeException {
    private final int status;
    private final String code;
    private final Map<String, Object> details;

    ApiException(int status, String message) {
        this(status, Integer.toString(status), message, null);
    }

    ApiException(int status, String code, String message, Map<String, Object> details) {
        super(message);
        this.status = status;
        this.code = code;
        this.details = details;
    }

    static ApiException invalid(String field) {
        return new ApiException(422, "VALIDATION_ERROR", "Некорректные параметры запроса",
                Json.obj("fields", java.util.List.of(field)));
    }

    int status() { return status; }

    Map<String, Object> dto() {
        return Json.obj("code", code, "message", getMessage(), "details", details);
    }
}
