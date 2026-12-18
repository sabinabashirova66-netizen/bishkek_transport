package kg.bishkek.transport;

import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DataAccessException;
import org.springframework.http.*;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.resource.NoResourceFoundException;

import org.yaml.snakeyaml.LoaderOptions;
import org.yaml.snakeyaml.Yaml;
import org.yaml.snakeyaml.constructor.SafeConstructor;

import java.io.IOException;
import java.util.Map;

@RestController
class ApiPresentation {
    private final ClassPathResource contract = new ClassPathResource("contracts/openapi.yaml");

    @GetMapping(value = "/openapi.yaml", produces = "application/yaml")
    ClassPathResource openapi() { return contract; }

    @GetMapping(value = "/openapi.json", produces = MediaType.APPLICATION_JSON_VALUE)
    Map<String, Object> openapiJson() throws IOException {
        try (var input = contract.getInputStream()) {
            return new Yaml(new SafeConstructor(new LoaderOptions())).load(input);
        }
    }

    @GetMapping(value = {"/docs", "/redoc"}, produces = MediaType.TEXT_HTML_VALUE)
    String docs() {
        return """
                <!doctype html>
                <html lang="ru"><meta charset="utf-8"><title>Ак-Жар · API v1</title>
                <h1>Ак-Жар · API v1</h1>
                <p>Контракт OpenAPI 3.1 в форматах <a href="/openapi.yaml">YAML</a> и <a href="/openapi.json">JSON</a>.</p>
                </html>
                """;
    }
}

@RestControllerAdvice
class ApiErrors {
    @ExceptionHandler(ApiException.class)
    ResponseEntity<Map<String, Object>> error(ApiException error) {
        return ResponseEntity.status(error.status()).contentType(MediaType.APPLICATION_JSON).body(error.dto());
    }

    @ExceptionHandler(DataAccessException.class)
    ResponseEntity<Map<String, Object>> database(DataAccessException exception) {
        org.slf4j.LoggerFactory.getLogger(ApiErrors.class).error("Database operation failed", exception);
        return error(new ApiException(503, "DATABASE_ERROR", "База данных недоступна", null));
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    ResponseEntity<Map<String, Object>> body() { return error(ApiException.invalid("body")); }

    @ExceptionHandler(NoResourceFoundException.class)
    ResponseEntity<Map<String, Object>> missing() { return error(new ApiException(404, "Маршрут API не найден")); }

    @ExceptionHandler(HttpRequestMethodNotSupportedException.class)
    ResponseEntity<Map<String, Object>> method() { return error(new ApiException(405, "Метод API недоступен")); }
}
