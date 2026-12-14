import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.AppenderBase;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.spring.MybatisSqlSessionFactoryBean;
import com.nageoffer.ai.ragent.framework.convention.RetrievedChunk;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.*;
import com.nageoffer.ai.ragent.knowledge.service.impl.ChunkMetadataResolver;
import com.nageoffer.ai.ragent.rag.config.*;
import com.nageoffer.ai.ragent.rag.core.intent.*;
import com.nageoffer.ai.ragent.rag.core.prompt.*;
import com.nageoffer.ai.ragent.rag.core.retrieval.*;
import com.nageoffer.ai.ragent.rag.core.retrieval.channel.*;
import com.nageoffer.ai.ragent.rag.core.retrieval.postprocessor.*;
import com.nageoffer.ai.ragent.rag.core.vector.PgVectorRetrieverService;
import com.nageoffer.ai.ragent.rag.dto.*;

import org.mybatis.spring.SqlSessionTemplate;
import org.springframework.jdbc.core.JdbcTemplate;

import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.Collectors;

public class ScheduleAB {
    record Input(
            String id,
            List<String> subs,
            List<String> leaves,
            List<String> refs,
            boolean unanswerable) {
        List<SubQuestionIntent> intents() {
            List<SubQuestionIntent> result = new ArrayList<>();
            for (int i = 0; i < subs.size(); i++) {
                String leaf = leaves.get(i);
                List<NodeScore> scores = List.of();
                if (leaf != null) {
                    String kb =
                            Map.of(
                                            "DB_FIN",
                                            "db_finance",
                                            "DB_MED",
                                            "db_medical",
                                            "DB_LAW",
                                            "db_law")
                                    .get(leaf);
                    var node =
                            IntentNode.builder()
                                    .id(leaf)
                                    .name(leaf)
                                    .collectionName(Objects.requireNonNull(kb))
                                    .build();
                    scores = List.of(new NodeScore(node, 0.9));
                }
                result.add(new SubQuestionIntent(subs.get(i), scores));
            }
            return List.copyOf(result);
        }
    }

    record Sample(
            String phase,
            int round,
            String id,
            int count,
            String arm,
            int order,
            long nanos,
            int embeddings,
            int queries,
            int reranks,
            int gateEmpty,
            boolean timeout,
            boolean failure,
            boolean degraded,
            boolean empty,
            boolean answerable,
            boolean allRefs,
            List<String> chunks,
            String error,
            long embedHTTP,
            long rankHTTP,
            long httpErrors) {}

    static class Monitor extends AppenderBase<ILoggingEvent> {
        final AtomicInteger embeddings = new AtomicInteger();
        final AtomicInteger queries = new AtomicInteger();
        final AtomicInteger reranks = new AtomicInteger();
        final AtomicInteger gateEmpty = new AtomicInteger();
        volatile boolean timeout, degraded;

        void reset() {
            embeddings.set(0);
            queries.set(0);
            reranks.set(0);
            gateEmpty.set(0);
            timeout = degraded = false;
        }

        protected void append(ILoggingEvent event) {
            String msg = event.getMessage();
            if (msg.contains("超时")) timeout = true;
            if (event.getLevel().isGreaterOrEqual(Level.ERROR)
                    || msg.contains("失败")
                    || msg.contains("闸门空转")) degraded = true;
            System.err.println(event.getLevel() + " " + event.getLoggerName() + " " + msg);
            if (event.getThrowableProxy() != null)
                System.err.println(event.getThrowableProxy().getClassName());
        }
    }

    static final Monitor monitor = new Monitor();
    final JdbcTemplate db = new JdbcTemplate(Bench.pool);
    final Models models = new Models();
    final RetrievalEngine serial, parallel;

    ScheduleAB() throws Exception {
        assert db.queryForObject("select current_database()", String.class).equals("schedule_ab");
        assert db.queryForObject(
                        "select count(*) from t_knowledge_vector where vector_dims(embedding)=1024",
                        Integer.class)
                == (Bench.smoke ? 3 : 337);
        var config = new MybatisConfiguration();
        config.setMapUnderscoreToCamelCase(true);
        config.setCacheEnabled(false);
        var builder = new MybatisSqlSessionFactoryBean();
        builder.setDataSource(Bench.pool);
        builder.setConfiguration(config);
        var factory = builder.getObject();
        config.addMapper(KnowledgeBaseMapper.class);
        config.addMapper(KnowledgeDocumentMapper.class);
        config.addMapper(KnowledgeChunkMapper.class);
        var sql = new SqlSessionTemplate(factory);
        var collections = new KbCollectionProvider(sql.getMapper(KnowledgeBaseMapper.class));
        assert collections.listActiveCollections().size() == 3;
        var metadata =
                new ChunkMetadataResolver(
                        sql.getMapper(KnowledgeChunkMapper.class),
                        sql.getMapper(KnowledgeDocumentMapper.class));
        var props = new SearchChannelProperties();
        props.afterPropertiesSet();
        var flags = new RAGConfigProperties();
        flags.setRerankEnabled(true);
        flags.setContextEnrichEnabled(true);
        var pools = new ThreadPoolExecutorConfig();
        var pg =
                new PgVectorRetrieverService(db, models.embedding) {
                    public float[] embedAndNormalize(String q) {
                        var result = super.embedAndNormalize(q);
                        monitor.embeddings.incrementAndGet();
                        return result;
                    }

                    public List<RetrievedChunk> retrieveByVector(float[] vec, RetrieveRequest req) {
                        var hits = super.retrieveByVector(vec, req);
                        monitor.queries.incrementAndGet();
                        return hits;
                    }
                };
        var vector = new VectorSearchChannel(pg, props, pools.innerRetrievalExecutor());
        var gate =
                new EvidenceGatePostProcessor(props, flags) {
                    public List<RetrievedChunk> process(
                            List<RetrievedChunk> chunks,
                            List<SearchChannelResult> results,
                            SearchContext ctx) {
                        var filtered = super.process(chunks, results, ctx);
                        if (!chunks.isEmpty() && filtered.isEmpty())
                            monitor.gateEmpty.incrementAndGet();
                        return filtered;
                    }
                };
        gate.afterPropertiesSet();
        List<SearchResultPostProcessor> post =
                List.of(
                        new DeduplicationPostProcessor(),
                        new FusionPostProcessor(props),
                        new MetadataEnrichmentPostProcessor(metadata, flags),
                        new RerankPostProcessor(this::rank, flags, props),
                        gate);
        var engine =
                new MultiChannelRetrievalEngine(
                        List.of(vector),
                        post,
                        new RetrievalScopeResolver(props, collections),
                        pools.ragRetrievalExecutor(),
                        props);
        var loader = new PromptTemplateLoader();
        var formatter = new DefaultContextFormatter(loader, props);
        serial = new RetrievalEngine(props, formatter, loader, engine, Runnable::run);
        parallel =
                new RetrievalEngine(props, formatter, loader, engine, pools.ragContextExecutor());
    }

    List<RetrievedChunk> rank(String query, List<RetrievedChunk> candidates, int topN) {
        var ranked = models.rerank.rerank(query, candidates, topN);
        if (ranked.isEmpty()
                || ranked.stream()
                        .anyMatch(c -> c.getDocName() == null || c.getRerankScore() == null))
            monitor.degraded = true;
        monitor.reranks.incrementAndGet();
        return ranked;
    }

    Sample run(
            Input q,
            List<SubQuestionIntent> input,
            boolean variant,
            String phase,
            int round,
            int order) {
        var engine = variant ? parallel : serial;
        monitor.reset();
        long e0 = models.embeddingCalls.get(),
                r0 = models.rerankCalls.get(),
                h0 = models.httpErrors.get(),
                t0 = models.timeouts.get();
        RetrievalContext result = null;
        long stop;
        String error = "";
        long start = System.nanoTime();
        try {
            result = engine.retrieve(input);
            stop = System.nanoTime();
        } catch (RuntimeException ex) {
            stop = System.nanoTime();
            error = ex.getClass().getSimpleName();
        }
        var chunks = result == null ? List.<RetrievedChunk>of() : result.getContextChunks();
        var docs = chunks.stream().map(RetrievedChunk::getDocName).collect(Collectors.toSet());
        var chunkIds = chunks.stream().map(RetrievedChunk::getId).toList();
        int queries = input.size() + (int) q.leaves().stream().filter(Objects::nonNull).count();
        monitor.timeout |= models.timeouts.get() != t0;
        boolean degraded =
                monitor.degraded
                        || monitor.timeout
                        || models.httpErrors.get() != h0
                        || monitor.embeddings.get() != input.size()
                        || monitor.reranks.get() != input.size()
                        || monitor.queries.get() != queries;
        return new Sample(
                phase,
                round,
                q.id(),
                input.size(),
                variant ? "B" : "A",
                order,
                stop - start,
                monitor.embeddings.get(),
                monitor.queries.get(),
                monitor.reranks.get(),
                monitor.gateEmpty.get(),
                monitor.timeout,
                result == null,
                degraded,
                chunks.isEmpty(),
                !q.unanswerable(),
                !q.unanswerable() && docs.containsAll(q.refs()),
                chunkIds,
                error,
                models.embeddingCalls.get() - e0,
                models.rerankCalls.get() - r0,
                models.httpErrors.get() - h0);
    }

    void pair(Input q, String phase, int round, int i, PrintWriter output) throws Exception {
        var input = q.intents();
        boolean first = (round + i) % 2 != 0;
        var a = run(q, input, first, phase, round, 1);
        var b = run(q, input, !first, phase, round, 2);
        output.println(Bench.json.writeValueAsString(a));
        output.println(Bench.json.writeValueAsString(b));
        output.flush();
        if (output.checkError()) throw new IOException("write failed");
        if (phase.equals("pilot")
                && (a.failure
                        || b.failure
                        || a.degraded
                        || b.degraded
                        || (a.answerable && (!a.allRefs || !b.allRefs))))
            throw new IllegalStateException(a + " vs " + b);
        if (a.degraded && b.degraded && (a.reranks + b.reranks) == 0)
            throw new IllegalStateException("both arms lost rerank, check service");
    }

    void execute(boolean pilot) throws Exception {
        var questions =
                new ArrayList<>(
                        Arrays.asList(
                                Bench.json.readValue(new File("inputs.json"), Input[].class)));
        Collections.shuffle(questions, new Random(913));
        assert questions.size() == (Bench.smoke ? 2 : 298);
        Path path = Path.of(pilot ? "pilot.jsonl" : "measurements.jsonl");
        try (var out =
                new PrintWriter(Files.newBufferedWriter(path, StandardOpenOption.CREATE_NEW))) {
            for (int group : List.of(2, 3)) {
                var bucket =
                        questions.stream()
                                .filter(q -> Math.min(q.subs.size(), 3) == group)
                                .toList();
                String phase = pilot ? "pilot" : "warmup";
                int count = Bench.smoke ? 1 : (pilot ? 4 : 20);
                for (int i = 0; i < count; i++) pair(bucket.get(i), phase, -1, i, out);
                out.flush();
            }
            if (pilot) return;
            for (int round = 0; round < (Bench.smoke ? 1 : 5); round++) {
                for (int i = 0; i < questions.size(); i++) {
                    var q = questions.get(i);
                    pair(q, "measured", round, i, out);
                    if ((i + 1) % 50 == 0)
                        System.out.println(
                                java.time.Instant.now()
                                        + " round="
                                        + (round + 1)
                                        + " pairs="
                                        + (i + 1));
                }
                out.flush();
                System.out.println("Completed round " + (round + 1));
            }
        }
    }

    public static void main(String[] args) {
        var root = (Logger) org.slf4j.LoggerFactory.getLogger("ROOT");
        root.detachAndStopAllAppenders();
        root.setLevel(Level.WARN);
        monitor.start();
        root.addAppender(monitor);
        Bench.connect("schedule_ab", 10);
        int exit = 0;
        try {
            System.out.println("JVM cpu=" + ThreadPoolExecutorConfig.CPU_COUNT);
            new ScheduleAB().execute(args[0].equals("pilot"));
        } catch (Throwable ex) {
            ex.printStackTrace();
            exit = 1;
        } finally {
            Bench.pool.close();
        }
        System.exit(exit);
    }
}
