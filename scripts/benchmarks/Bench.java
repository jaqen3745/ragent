import com.fasterxml.jackson.databind.ObjectMapper;
import com.zaxxer.hikari.HikariDataSource;

import org.springframework.jdbc.core.JdbcTemplate;

final class Bench {
    static final ObjectMapper json = new ObjectMapper();
    static final HikariDataSource pool = new HikariDataSource();
    static final boolean smoke = !"live".equals(System.getenv("BENCH_MODE"));

    static void connect(String database, int size) {
        if (!Bench.class.desiredAssertionStatus()) throw new IllegalStateException("Use -ea");
        int port = Integer.parseInt(System.getenv("BENCH_PG_PORT"));
        pool.setJdbcUrl("jdbc:postgresql://127.0.0.1:" + port + "/" + database);
        pool.setUsername("postgres");
        pool.setPassword(System.getenv("BENCH_PASSWORD"));
        pool.setMaximumPoolSize(size);
        String run =
                new JdbcTemplate(pool).queryForObject("select marker from bench_run", String.class);
        if (!run.equals(System.getenv("BENCH_RUN")))
            throw new IllegalStateException("Unexpected database");
    }
}
