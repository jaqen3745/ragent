import com.nageoffer.ai.ragent.infra.config.AIModelProperties;
import com.nageoffer.ai.ragent.infra.embedding.*;
import com.nageoffer.ai.ragent.infra.model.*;
import com.nageoffer.ai.ragent.infra.rerank.*;
import com.nageoffer.ai.ragent.rag.config.HttpClientConfig;

import java.util.*;
import java.util.concurrent.atomic.AtomicLong;

class Models {
    final RoutingEmbeddingService embedding;
    final RoutingRerankService rerank;
    final AtomicLong embeddingCalls = new AtomicLong();
    final AtomicLong rerankCalls = new AtomicLong();
    final AtomicLong httpErrors = new AtomicLong();
    final AtomicLong timeouts = new AtomicLong();

    Models() {
        var properties = new AIModelProperties();
        var provider = new AIModelProperties.ProviderConfig();
        String host = Bench.smoke ? "127.0.0.1" : "dashscope.aliyuncs.com";
        provider.setUrl(
                Bench.smoke
                        ? "http://127.0.0.1:" + Integer.parseInt(System.getenv("BENCH_MOCK_PORT"))
                        : "https://" + host);
        provider.setApiKey(
                Objects.requireNonNull(
                        System.getenv(Bench.smoke ? "BENCH_RUN" : "BAILIAN_API_KEY")));
        provider.setEndpoints(
                Map.of(
                        "embedding",
                        "/compatible-mode/v1/embeddings",
                        "rerank",
                        "/api/v1/services/rerank/text-rerank/text-rerank"));
        properties.setProviders(Map.of("bailian", provider));
        var emb = candidate("eval-embedding", "RAGENT_EMBEDDING_MODEL");
        emb.setDimension(Integer.valueOf(System.getenv("RAGENT_EMBEDDING_DIMENSION")));
        var rank = candidate("eval-rerank", "RAGENT_RERANK_MODEL");
        assert emb.getModel().equals("qwen3.7-text-embedding-flash") && emb.getDimension() == 1024;
        assert rank.getModel().equals("qwen3.7-text-rerank");
        properties.getEmbedding().setCandidates(List.of(emb));
        properties.getEmbedding().setDefaultModel(emb.getId());
        properties.getRerank().setCandidates(List.of(rank));
        properties.getRerank().setDefaultModel(rank.getId());
        var store = new ModelHealthStore(properties);
        var selector = new ModelSelector(properties, store);
        var routing = new ModelRoutingExecutor(store);
        var http =
                new HttpClientConfig()
                        .syncHttpClient()
                        .newBuilder()
                        .followRedirects(false)
                        .addInterceptor(
                                chain -> {
                                    var request = chain.request();
                                    if (!request.url().host().equals(host))
                                        throw new java.io.IOException("unexpected host");
                                    boolean vector =
                                            request.url().encodedPath().endsWith("embeddings");
                                    (vector ? embeddingCalls : rerankCalls).incrementAndGet();
                                    try {
                                        var response = chain.proceed(request);
                                        if (!response.isSuccessful()) {
                                            httpErrors.incrementAndGet();
                                            System.err.println(
                                                    "HTTP failure "
                                                            + response.code()
                                                            + " vector="
                                                            + vector);
                                        }
                                        return response;
                                    } catch (java.io.IOException e) {
                                        httpErrors.incrementAndGet();
                                        if (e instanceof java.io.InterruptedIOException)
                                            timeouts.incrementAndGet();
                                        throw e;
                                    }
                                })
                        .build();
        embedding =
                new RoutingEmbeddingService(
                        selector, routing, List.of(new BaiLianEmbeddingClient(http)));
        rerank =
                new RoutingRerankService(selector, routing, List.of(new BaiLianRerankClient(http)));
        System.out.println(
                System.getenv("BENCH_MODE")
                        + " "
                        + emb.getModel()
                        + " dim="
                        + emb.getDimension()
                        + " rerank="
                        + rank.getModel());
    }

    static AIModelProperties.ModelCandidate candidate(String id, String var) {
        var item = new AIModelProperties.ModelCandidate();
        item.setId(id);
        item.setProvider("bailian");
        item.setModel(Objects.requireNonNull(System.getenv(var)));
        return item;
    }
}
