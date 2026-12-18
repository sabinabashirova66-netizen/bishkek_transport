package kg.bishkek.transport;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

final class Json {
    private static final ObjectMapper MAPPER = new ObjectMapper();
    private static final ObjectMapper SORTED = MAPPER.copy().enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS);
    private static final Instant START = Instant.parse("2026-12-05T01:00:00Z");

    private Json() {}

    static Map<String, Object> obj(Object... pairs) {
        Map<String, Object> result = new LinkedHashMap<>();
        for (int i = 0; i < pairs.length; i += 2) {
            result.put((String) pairs[i], pairs[i + 1]);
        }
        return result;
    }

    @SuppressWarnings("unchecked")
    static <T> T get(Map<String, Object> map, String name) {
        return (T) map.get(name);
    }

    static int integer(Map<String, Object> map, String name) {
        return ((Number) map.get(name)).intValue();
    }

    static double number(Map<String, Object> map, String name) {
        return ((Number) map.get(name)).doubleValue();
    }

    static String time(int second) {
        return START.plusSeconds(second).toString();
    }

    static int second(Map<String, Object> map, String field) {
        return (int) (Instant.parse(get(map, field)).getEpochSecond() - START.getEpochSecond());
    }

    static <T> T parse(String value, TypeReference<T> type) {
        if (value == null) return null;
        try {
            return MAPPER.readValue(value, type);
        } catch (JsonProcessingException error) {
            throw new IllegalArgumentException("Invalid stored JSON", error);
        }
    }

    static Map<String, Object> map(String value) {
        return parse(value, new TypeReference<>() {});
    }

    static String encode(Object value) {
        return encode(MAPPER, value);
    }

    static String sorted(Object value) {
        return encode(SORTED, value);
    }

    private static String encode(ObjectMapper mapper, Object value) {
        try {
            return mapper.writeValueAsString(value);
        } catch (JsonProcessingException error) {
            throw new IllegalArgumentException("Cannot serialize JSON", error);
        }
    }

    static byte[] digest(String algorithm, byte[] bytes) {
        try {
            return MessageDigest.getInstance(algorithm).digest(bytes);
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException(error);
        }
    }

    static String sha256(String value) {
        return HexFormat.of().formatHex(digest("SHA-256", value.getBytes(StandardCharsets.UTF_8)));
    }

    static String uuid5(String namespace, String value) {
        UUID uuid = UUID.fromString(namespace);
        byte[] name = value.getBytes(StandardCharsets.UTF_8);
        byte[] input = ByteBuffer.allocate(16 + name.length).putLong(uuid.getMostSignificantBits())
                .putLong(uuid.getLeastSignificantBits()).put(name).array();
        byte[] hash = digest("SHA-1", input);
        hash[6] = (byte) ((hash[6] & 0x0f) | 0x50);
        hash[8] = (byte) ((hash[8] & 0x3f) | 0x80);
        ByteBuffer result = ByteBuffer.wrap(hash);
        return new UUID(result.getLong(), result.getLong()).toString();
    }

    static Object dbValue(Object value) {
        if (value instanceof org.postgresql.util.PGobject json && "json".equals(json.getType())) {
            return parse(json.getValue(), new TypeReference<Object>() {});
        }
        if (value instanceof java.sql.Timestamp timestamp) return timestamp.toInstant().toString();
        if (value instanceof OffsetDateTime timestamp) return timestamp.toInstant().toString();
        return value;
    }
}
