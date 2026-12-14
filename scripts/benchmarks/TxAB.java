import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.config.GlobalConfig;
import com.baomidou.mybatisplus.spring.MybatisSqlSessionFactoryBean;
import com.nageoffer.ai.ragent.core.chunk.model.*;
import com.nageoffer.ai.ragent.core.ingest.*;
import com.nageoffer.ai.ragent.core.ingest.embed.ChunkEmbeddingService;
import com.nageoffer.ai.ragent.core.ingest.sink.ChunkIndexWriter;
import com.nageoffer.ai.ragent.framework.context.*;
import com.nageoffer.ai.ragent.framework.database.MyMetaObjectHandler;
import com.nageoffer.ai.ragent.infra.token.HeuristicTokenCounterService;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeChunkMapper;
import com.nageoffer.ai.ragent.knowledge.sink.RelationalChunkSink;
import com.nageoffer.ai.ragent.rag.core.vector.PgVectorStoreService;
import com.nageoffer.ai.ragent.rag.core.vector.sink.VectorChunkSink;

import org.mybatis.spring.SqlSessionTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.io.PrintWriter;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;

public class TxAB {
    record Raw(String doc, int index, String content) {}

    record Doc(DocumentRef ref, List<Chunk> chunks, List<EmbeddedChunk> old) {}

    record Receipt(String xid, int pid) {}

    record Result(
            String phase,
            int round,
            String doc,
            int blocks,
            String arm,
            int order,
            String xid,
            int pid,
            double heldMs,
            double totalMs,
            int relational,
            int vectors,
            int retired,
            boolean sameTransaction,
            String digest,
            String contentDigest,
            String error,
            long requests,
            long timeouts,
            long httpErrors) {}

    final JdbcTemplate db = new JdbcTemplate(Bench.pool);
    final TransactionTemplate tx =
            new TransactionTemplate(new DataSourceTransactionManager(Bench.pool));
    final Models models = new Models();
    final ChunkEmbeddingService encoder = new ChunkEmbeddingService(models.embedding);
    final VectorTarget target = new VectorTarget("tx_test", "eval-embedding", 1024);
    final ChunkIndexWriter writer;

    TxAB() throws Exception {
        assert db.queryForObject("show track_commit_timestamp", String.class).equals("on");
        db.execute("create table tx_clock(started timestamptz, pid int)");
        var factory = new MybatisSqlSessionFactoryBean();
        var config = new MybatisConfiguration();
        config.setMapUnderscoreToCamelCase(true);
        factory.setDataSource(Bench.pool);
        factory.setConfiguration(config);
        factory.setGlobalConfig(
                new GlobalConfig()
                        .setDbConfig(new GlobalConfig.DbConfig())
                        .setMetaObjectHandler(new MyMetaObjectHandler()));
        var session = new SqlSessionTemplate(factory.getObject());
        config.addMapper(KnowledgeChunkMapper.class);
        var relational =
                new RelationalChunkSink(
                        session.getMapper(KnowledgeChunkMapper.class),
                        new HeuristicTokenCounterService());
        var vector = new VectorChunkSink(new PgVectorStoreService(db, Bench.json));
        writer = new ChunkIndexWriter(List.of(relational, vector), tx);
    }

    List<Doc> load(boolean pilot) throws Exception {
        Map<String, List<Raw>> data = new TreeMap<>();
        for (String line : Files.readAllLines(Path.of("corpus.jsonl"))) {
            Raw row = Bench.json.readValue(line, Raw.class);
            data.computeIfAbsent(row.doc(), k -> new ArrayList<>()).add(row);
        }
        assert data.size() == (Bench.smoke ? 3 : 108);
        int index = 0;
        List<Doc> docs = new ArrayList<>();
        Set<Integer> seen = new HashSet<>();
        for (List<Raw> rows : data.values()) {
            String id = Integer.toString(++index);
            if (pilot && !seen.add(rows.size())) continue;
            var next = new ArrayList<Chunk>();
            var previous = new ArrayList<Chunk>();
            rows.sort(Comparator.comparingInt(Raw::index));
            for (Raw r : rows) {
                String key = id + "-" + r.index();
                String text = r.content();
                next.add(new Chunk("n" + key, r.index(), r.content(), text, null));
                previous.add(new Chunk("o" + key, r.index(), r.content(), text, null));
            }
            var ref = DocumentRef.of(id, "1");
            docs.add(new Doc(ref, List.copyOf(next), encoder.embed(previous, target)));
        }
        Collections.shuffle(docs, new Random(913));
        return docs;
    }

    void restore(Doc d) {
        String id = d.ref.docId();
        tx.executeWithoutResult(
                status -> {
                    db.update("delete from t_knowledge_chunk where doc_id=?", id);
                    writer.replaceDocument(target, d.ref, d.old);
                });
        int oldRows =
                db.queryForObject(
                        "select count(*) from t_knowledge_vector v join t_knowledge_chunk c on"
                            + " c.id=v.id where c.doc_id=? and c.deleted=0 and c.id like 'o%' and"
                            + " v.content=c.content and vector_dims(v.embedding)=1024",
                        Integer.class, id);
        assert oldRows == d.chunks.size();
    }

    Result run(Doc d, boolean outside, String phase, int round, int order) {
        restore(d);
        String id = d.ref.docId();
        String arm = outside ? "B" : "A";
        long calls = models.embeddingCalls.get(),
                errors = models.httpErrors.get(),
                timeouts = models.timeouts.get();
        long start = System.nanoTime();
        try {
            var prepared = outside ? encoder.embed(d.chunks, target) : null;
            var receipt =
                    tx.execute(
                            status -> {
                                assert status.isNewTransaction();
                                var marker =
                                        db.queryForObject(
                                                "insert into tx_clock"
                                                    + " values(transaction_timestamp(),pg_backend_pid())"
                                                    + " returning xmin::text,pid",
                                                (rs, row) ->
                                                        new Receipt(rs.getString(1), rs.getInt(2)));
                                var embedded = outside ? prepared : encoder.embed(d.chunks, target);
                                writer.replaceDocument(target, d.ref, embedded);
                                return marker;
                            });
            double total = (System.nanoTime() - start) / 1e6;
            double held =
                    db.queryForObject(
                            "select extract(epoch from pg_xact_commit_timestamp(xmin)-started)*1000"
                                + " from tx_clock where xmin=?::xid",
                            Double.class,
                            receipt.xid);
            return db.queryForObject(
                    """
with c as (select *,xmin::text as x from t_knowledge_chunk where doc_id=?),
     v as (select *,xmin::text as x from t_knowledge_vector where metadata->>'doc_id'=?)
select (select count(*) from c where deleted=0), (select count(*) from v),
       (select count(*) from c where deleted=1),
       (select bool_and(x=?) from c) and (select bool_and(x=?) from v)
         and bool_and(c.content=v.content and vector_dims(v.embedding)=1024),
       md5(string_agg(c.id||c.content_hash||c.embedding_text||v.metadata::text||v.embedding::text,'' order by c.id)),
       count(*), md5(string_agg(c.id||c.content_hash||c.embedding_text||v.metadata::text,'' order by c.id))
from c join v on c.id=v.id where c.deleted=0
""",
                    (rs, row) ->
                            new Result(
                                    phase,
                                    round,
                                    id,
                                    d.chunks.size(),
                                    arm,
                                    order,
                                    receipt.xid,
                                    receipt.pid,
                                    held,
                                    total,
                                    rs.getInt(1),
                                    rs.getInt(2),
                                    rs.getInt(3),
                                    rs.getBoolean(4) && rs.getInt(6) == d.chunks.size(),
                                    rs.getString(5),
                                    rs.getString(7),
                                    "",
                                    models.embeddingCalls.get() - calls,
                                    models.timeouts.get() - timeouts,
                                    models.httpErrors.get() - errors),
                    id,
                    id,
                    receipt.xid,
                    receipt.xid);
        } catch (RuntimeException ex) {
            System.err.println(id + " " + arm + " " + ex.getClass().getSimpleName());
            return new Result(
                    phase,
                    round,
                    id,
                    d.chunks.size(),
                    arm,
                    order,
                    "",
                    0,
                    0,
                    (System.nanoTime() - start) / 1e6,
                    0,
                    0,
                    0,
                    false,
                    "",
                    "",
                    ex.getClass().getSimpleName(),
                    models.embeddingCalls.get() - calls,
                    models.timeouts.get() - timeouts,
                    models.httpErrors.get() - errors);
        }
    }

    void pair(Doc d, String phase, int round, int seq, PrintWriter out) throws Exception {
        boolean first = (round + seq) % 2 != 0;
        var a = run(d, first, phase, round, 1);
        var b = run(d, !first, phase, round, 2);
        for (var result : List.of(a, b)) out.println(Bench.json.writeValueAsString(result));
        out.flush();
        if (out.checkError()) throw new java.io.IOException("write failed");
        if (!phase.equals("measured")) {
            for (var r : List.of(a, b)) {
                assert r.sameTransaction
                                && r.heldMs > 0
                                && r.relational == r.blocks
                                && r.vectors == r.blocks
                                && r.retired == r.blocks
                        : r;
            }
            assert a.contentDigest.equals(b.contentDigest);
            assert a.requests == 1 && b.requests == 1;
        }
    }

    void execute(boolean pilot) throws Exception {
        var docs = load(pilot);
        for (Doc d : docs) restore(d);
        System.out.println("Initial documents=" + docs.size() + " at " + Instant.now());
        Path path = Path.of(pilot ? "tx-pilot.jsonl" : "tx-measurements.jsonl");
        try (var out =
                new PrintWriter(Files.newBufferedWriter(path, StandardOpenOption.CREATE_NEW))) {
            if (pilot) {
                for (int i = 0; i < docs.size(); i++) pair(docs.get(i), "pilot", 0, i, out);
                return;
            }
            int[] warmed = new int[3];
            for (Doc d : docs) {
                int bin = d.chunks.size() == 1 ? 0 : d.chunks.size() <= 4 ? 1 : 2;
                if (warmed[bin]++ < 5) pair(d, "warmup", -1, warmed[bin], out);
            }
            for (int round = 0; round < 2; round++) {
                for (int i = 0; i < docs.size(); i++) {
                    pair(docs.get(i), "measured", round, i, out);
                    if ((i + 1) % 36 == 0)
                        System.out.println("Completed pairs=" + (round * docs.size() + i + 1));
                }
            }
        }
    }

    public static void main(String[] args) throws Exception {
        ((Logger) org.slf4j.LoggerFactory.getLogger("ROOT")).setLevel(Level.WARN);
        Bench.connect(args[0].equals("pilot") ? "tx_pilot" : "tx_ab", 4);
        UserContext.set(LoginUser.builder().username("bench").userId("1").build());
        try {
            new TxAB().execute(args[0].equals("pilot"));
        } finally {
            UserContext.clear();
            Bench.pool.close();
        }
    }
}
