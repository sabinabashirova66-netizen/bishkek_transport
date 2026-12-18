package kg.bishkek.transport;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.autoconfigure.flyway.FlywayMigrationStrategy;
import org.springframework.context.annotation.Bean;
import org.springframework.jdbc.core.JdbcTemplate;

import javax.sql.DataSource;
import java.util.List;

@SpringBootApplication
public class TransportApplication {
    public static void main(String[] args) {
        SpringApplication.run(TransportApplication.class, args);
    }

    @Bean
    FlywayMigrationStrategy transportMigrations(DataSource source) {
        return flyway -> {
            JdbcTemplate jdbc = new JdbcTemplate(source);
            boolean legacy = Boolean.TRUE.equals(jdbc.queryForObject(
                    "select to_regclass('public.alembic_version') is not null and " +
                    "to_regclass('public.flyway_schema_history') is null", Boolean.class));
            if (legacy) {
                var versions = jdbc.queryForList("select version_num from alembic_version", String.class);
                if (!versions.equals(List.of("0005")) && !versions.equals(List.of("0006"))) {
                    throw new IllegalStateException("Alembic must be at revision 0005 or 0006 before migration");
                }
                flyway.baseline();
            }
            flyway.migrate();
        };
    }
}
