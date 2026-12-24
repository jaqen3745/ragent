/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements.  See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package com.nageoffer.ai.ragent.core.ingest;

import com.nageoffer.ai.ragent.framework.errorcode.BaseErrorCode;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.framework.exception.ServiceException;
import lombok.extern.slf4j.Slf4j;
import okhttp3.ConnectionPool;
import okhttp3.MediaType;
import okhttp3.MultipartBody;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import okio.BufferedSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import tools.jackson.core.JacksonException;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/**
 * 调用 Python 入库服务，接口见 agent-py/docs/ingest.md
 * <p>
 * 文件本身有问题时抛 {@link ClientException}，任务不再重试；其余抛 {@link ServiceException}，由任务表重试
 */
@Slf4j
@Component
public class IngestServiceClient {

    private static final MediaType JSON = MediaType.get("application/json");
    private static final MediaType BINARY = MediaType.get("application/octet-stream");
    private static final String UNAVAILABLE = "入库服务暂时不可用，请稍后重试";
    private static final String INTERRUPTED = "入库服务处理中断，请稍后重试";
    /**
     * 对方每 15 秒至少发一行，这么久没动静就是挂了
     */
    private static final Duration SILENCE = Duration.ofSeconds(60);
    private static final int TEXTS_PER_CALL = 200;

    private final IngestionServiceProperties properties;
    private final ObjectMapper objectMapper;
    private final OkHttpClient client;

    @Autowired
    public IngestServiceClient(IngestionServiceProperties properties, ObjectMapper objectMapper) {
        this(properties, objectMapper, SILENCE);
    }

    IngestServiceClient(IngestionServiceProperties properties, ObjectMapper objectMapper, Duration silence) {
        this.properties = properties;
        this.objectMapper = objectMapper;
        this.client = new OkHttpClient.Builder()
                // 不复用连接：对方空闲几秒就会关掉，撞上了这次请求就失败
                .connectionPool(new ConnectionPool(0, 1, TimeUnit.SECONDS))
                .connectTimeout(Duration.ofSeconds(3))
                .writeTimeout(silence)
                .readTimeout(silence)
                // 重发一遍等于把整份文档再处理一次，失败交给任务表
                .retryOnConnectionFailure(false)
                .build();
    }

    /**
     * 解析、分块、向量化一份文件，全部成功才返回
     *
     * @param assetBaseUrl 图片存好后的公开地址前缀，分块里的图片链接要用
     */
    public List<ChunkResult> process(DocumentRef doc, String mimeType, byte[] bytes, IngestionPlan plan,
                                     VectorTarget target, String assetBaseUrl, Listener listener) {
        ChunkBudget budget = plan.spec().budget();
        Map<String, Object> request = new HashMap<>(Map.of(
                "documentId", doc.docId(),
                "fileName", doc.filename() == null ? "" : doc.filename(),
                "mimeType", mimeType,
                "assetBaseUrl", assetBaseUrl,
                "parseProfile", plan.spec().parseProfile().getCode(),
                "budget", budget.isWholeDocument()
                        ? Map.of("maxChars", -1, "overlapChars", 0, "rowsPerChunk", -1)
                        : Map.of("maxChars", budget.maxChars(), "overlapChars", budget.overlapChars(),
                        "rowsPerChunk", budget.rowsPerChunk(), "toleranceFactor", budget.toleranceFactor()),
                "vector", vector(target)));
        if (plan.processing() != null) {
            request.put("processing", plan.processing());
        }
        RequestBody body = new MultipartBody.Builder().setType(MultipartBody.FORM)
                .addFormDataPart("request", write(request))
                // 真正的文件名在 request 里，这里只是表单要求有一个
                .addFormDataPart("file", "file", RequestBody.create(bytes, BINARY))
                .build();
        try (Response response = client.newCall(request("/ingest/v1/documents", body)).execute()) {
            return readLines(response.body().source(), target, listener);
        } catch (IOException | JacksonException e) {
            throw unavailable(e);
        }
    }

    private List<ChunkResult> readLines(BufferedSource source, VectorTarget target, Listener listener) throws IOException {
        List<ChunkResult> chunks = new ArrayList<>();
        String text;
        while ((text = source.readUtf8Line()) != null) {
            JsonNode line = objectMapper.readTree(text);
            switch (line.path("type").asString("")) {
                case "step" -> listener.onStep(new IngestionStep(line.path("name").asString(""), line.path("status").asString(""),
                        line.path("durationMs").asLong(0), line.path("message").asString(""),
                        line.has("sample") ? toMap(line.get("sample")) : null));
                case "asset" -> listener.onAsset(line.path("key").asString(""), line.path("mime").asString(""),
                        Base64.getDecoder().decode(line.path("data").asString("")));
                case "chunk" -> chunks.add(new ChunkResult(line.path("index").asInt(0), line.path("content").asString(""),
                        line.path("embeddingText").asString(""),
                        toMap(line.path("metadata")),
                        decode(line.path("vector").asString(""), target)));
                case "done" -> {
                    if (line.path("chunkCount").asInt(0) != chunks.size()) {
                        throw new ServiceException(INTERRUPTED);
                    }
                    return chunks;
                }
                case "ping" -> {
                }
                // error，或者还没开始处理就被拒绝的普通响应
                default -> throw failure(line);
            }
        }
        throw new ServiceException(INTERRUPTED);
    }

    /**
     * 文本转向量，返回顺序和入参一致
     */
    public List<float[]> embed(List<String> texts, VectorTarget target) {
        List<float[]> vectors = new ArrayList<>(texts.size());
        for (int from = 0; from < texts.size(); from += TEXTS_PER_CALL) {
            List<String> batch = texts.subList(from, Math.min(from + TEXTS_PER_CALL, texts.size()));
            RequestBody body = RequestBody.create(write(Map.of("vector", vector(target), "texts", batch)), JSON);
            call("/ingest/v1/embeddings", body).path("vectors").forEach(each -> vectors.add(decode(each.asString(""), target)));
        }
        if (vectors.size() != texts.size()) {
            throw new ServiceException("向量条数不对，要 " + texts.size() + " 条，返回 " + vectors.size() + " 条");
        }
        return vectors;
    }

    /**
     * 保存数据通道前检查配置，不合法时抛出说明原因的 {@link ClientException}
     */
    public void validate(JsonNode processing) {
        call("/ingest/v1/pipelines/validate", RequestBody.create(write(processing), JSON));
    }

    private JsonNode call(String path, RequestBody body) {
        JsonNode result;
        try (Response response = client.newCall(request(path, body)).execute()) {
            result = objectMapper.readTree(response.body().bytes());
        } catch (IOException | JacksonException e) {
            throw unavailable(e);
        }
        if (!"0".equals(result.path("code").asString(""))) {
            throw failure(result);
        }
        return result.path("data");
    }

    private static Map<String, Object> vector(VectorTarget target) {
        return Map.of("model", target.embeddingModel(), "dimension", target.dimension());
    }

    /**
     * 向量是 float32 小端字节的 base64
     */
    private static float[] decode(String text, VectorTarget target) {
        ByteBuffer buffer = ByteBuffer.wrap(Base64.getDecoder().decode(text)).order(ByteOrder.LITTLE_ENDIAN);
        float[] vector = new float[buffer.remaining() / Float.BYTES];
        buffer.asFloatBuffer().get(vector);
        if (vector.length != target.dimension()) {
            throw new ServiceException("向量维度不对，要 " + target.dimension() + " 维，返回 " + vector.length + " 维");
        }
        return vector;
    }

    private Request request(String path, RequestBody body) {
        return new Request.Builder().url(properties.getServiceUrl() + path)
                .header("Authorization", "Bearer " + properties.getServiceToken()).post(body).build();
    }

    private Map<String, Object> toMap(JsonNode node) {
        return objectMapper.convertValue(node, new TypeReference<>() {
        });
    }

    private String write(Object value) {
        try {
            return objectMapper.writeValueAsString(value);
        } catch (JacksonException e) {
            throw new IllegalStateException(e);
        }
    }

    private static RuntimeException failure(JsonNode result) {
        String message = result.path("message").asString(UNAVAILABLE);
        return BaseErrorCode.CLIENT_ERROR.code().equals(result.path("code").asString(""))
                ? new ClientException(message) : new ServiceException(message);
    }

    private static ServiceException unavailable(Exception cause) {
        log.error("调用入库服务失败", cause);
        return new ServiceException(UNAVAILABLE);
    }

    /**
     * 处理过程中陆续收到的东西
     */
    public interface Listener {

        void onStep(IngestionStep step);

        void onAsset(String key, String mimeType, byte[] content);
    }

    /**
     * 还没有分配 ID 的分块
     */
    public record ChunkResult(int index, String content, String embeddingText, Map<String, Object> metadata, float[] embedding) {
    }
}
