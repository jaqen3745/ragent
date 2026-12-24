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

import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.framework.exception.ServiceException;
import mockwebserver3.MockResponse;
import mockwebserver3.MockWebServer;
import mockwebserver3.RecordedRequest;
import mockwebserver3.SocketEffect;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.json.JsonMapper;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 重点是“没收到 done 就不算成功”：连接断了、对方没动静、条数对不上，都不能当成处理完了去写库
 */
class IngestServiceClientTest {

    private static final DocumentRef DOC = new DocumentRef("7", "1", "说明.md");
    private static final VectorTarget TARGET = new VectorTarget("kb", "model-a", 2);
    private static final String STEP = "{\"type\":\"step\",\"name\":\"parse\",\"status\":\"success\",\"durationMs\":12,\"message\":\"好\"}\n";

    private final ObjectMapper mapper = new JsonMapper();
    private final List<IngestionStep> steps = new ArrayList<>();
    private final List<String> assets = new ArrayList<>();
    private MockWebServer server;
    private IngestServiceClient client;

    @BeforeEach
    void start() throws Exception {
        server = new MockWebServer();
        server.start();
        IngestionServiceProperties properties = new IngestionServiceProperties();
        properties.setServiceUrl("http://127.0.0.1:" + server.getPort());
        properties.setServiceToken("secret");
        client = new IngestServiceClient(properties, mapper, Duration.ofMillis(500));
    }

    @AfterEach
    void stop() {
        server.close();
    }

    @Test
    void collectsChunksUntilDone() throws Exception {
        reply(STEP + "{\"type\":\"ping\"}\n"
                + "{\"type\":\"asset\",\"key\":\"a.png\",\"mime\":\"image/png\",\"data\":\"" + Base64.getEncoder().encodeToString("图".getBytes()) + "\"}\n"
                + chunk(0, "正文", 1.5f, -2f) + "{\"type\":\"done\",\"parser\":\"Markdown\",\"chunkCount\":1}\n");

        List<IngestServiceClient.ChunkResult> chunks = process(IngestionSpec.defaults());

        assertEquals(1, chunks.size());
        assertEquals("正文", chunks.get(0).content());
        assertEquals("说明.md", chunks.get(0).metadata().get("source_file"));
        assertArrayEquals(new float[]{1.5f, -2f}, chunks.get(0).embedding());
        assertEquals(List.of(new IngestionStep("parse", "success", 12, "好", null)), steps);
        assertEquals(List.of("a.png image/png 图"), assets);

        RecordedRequest request = server.takeRequest(1, TimeUnit.SECONDS);
        assertEquals("Bearer secret", request.getHeaders().get("Authorization"));
        String body = request.getBody().utf8();
        assertTrue(body.contains("\r\n文件内容\r\n"));
        JsonNode command = mapper.readTree(body.substring(body.indexOf('{'), body.indexOf("}\r\n") + 1));
        assertEquals("说明.md", command.path("fileName").asString());
        assertEquals(1024, command.path("budget").path("maxChars").asInt());
        assertEquals("model-a", command.path("vector").path("model").asString());
    }

    @Test
    void wholeDocumentIsSentAsMinusOne() throws Exception {
        reply(chunk(0, "正文", 1, 1) + "{\"type\":\"done\",\"chunkCount\":1}\n");
        process(IngestionSpec.of(ParseProfile.FAST, ChunkBudget.wholeDocument()));
        assertTrue(server.takeRequest().getBody().utf8().contains("\"maxChars\":-1"));
    }

    @Test
    void passesThePipelineThroughUntouched() throws Exception {
        String processing = "{\"allowedTypes\":[\"PDF\"],\"enricher\":{\"tasks\":[{\"type\":\"summary\"}]}}";
        reply("{\"type\":\"step\",\"name\":\"enrich\",\"status\":\"success\",\"durationMs\":1,\"message\":\"\",\"sample\":{\"summary\":\"好\"}}\n"
                + chunk(0, "正文", 1, 1) + "{\"type\":\"done\",\"chunkCount\":1}\n");
        process(new IngestionPlan(IngestionSpec.defaults(), mapper.readTree(processing)));
        assertTrue(server.takeRequest().getBody().utf8().contains("\"processing\":" + processing));
        assertEquals("好", steps.get(0).sample().get("summary"));

        reply("{\"code\":\"A000001\",\"message\":\"分块加工至少要选一项\"}");
        ClientException e = assertThrows(ClientException.class, () -> client.validate(mapper.readTree(processing)));
        assertEquals("分块加工至少要选一项", e.getMessage());
        assertEquals(processing, server.takeRequest().getBody().utf8());
    }

    @Test
    void fileProblemsAreNotRetriedButServiceProblemsAre() {
        reply(STEP + "{\"type\":\"error\",\"code\":\"A000001\",\"message\":\"文件已损坏\"}\n");
        assertEquals("文件已损坏", assertThrows(ClientException.class, () -> process(IngestionSpec.defaults())).getMessage());
        assertEquals(1, steps.size());

        reply("{\"type\":\"error\",\"code\":\"B000001\",\"message\":\"向量化失败\"}\n");
        assertEquals("向量化失败", assertThrows(ServiceException.class, () -> process(IngestionSpec.defaults())).getMessage());

        // 还没开始处理就被拒绝，返回的是普通响应
        reply("{\"code\":\"B000001\",\"message\":\"口令不对\"}");
        assertEquals("口令不对", assertThrows(ServiceException.class, () -> process(IngestionSpec.defaults())).getMessage());
    }

    @Test
    void anIncompleteReplyIsAFailure() {
        reply(chunk(0, "正文", 1, 1));
        assertThrows(ServiceException.class, () -> process(IngestionSpec.defaults()));

        reply(chunk(0, "正文", 1, 1) + "{\"type\":\"done\",\"chunk");
        assertThrows(ServiceException.class, () -> process(IngestionSpec.defaults()));

        reply(chunk(0, "正文", 1, 1) + "{\"type\":\"done\",\"chunkCount\":2}\n");
        assertThrows(ServiceException.class, () -> process(IngestionSpec.defaults()));

        server.enqueue(new MockResponse.Builder().body(chunk(0, "正文", 1, 1).repeat(2000))
                .onResponseBody(new SocketEffect.CloseSocket()).build());
        assertThrows(ServiceException.class, () -> process(IngestionSpec.defaults()));
    }

    @Test
    void silenceIsTreatedAsACrash() {
        server.enqueue(new MockResponse.Builder().onResponseStart(SocketEffect.Stall.INSTANCE).build());
        assertThrows(ServiceException.class, () -> process(IngestionSpec.defaults()));
        // 只发了一次，没有自动重发
        assertEquals(1, server.getRequestCount());
    }

    @Test
    void neverReusesAConnectionTheServerMayHaveClosed() throws Exception {
        for (int i = 0; i < 2; i++) {
            reply("{\"code\":\"0\",\"data\":{\"vectors\":[\"" + encode(1, 2) + "\"]}}");
            client.embed(List.of("甲"), TARGET);
        }
        assertNotEquals(server.takeRequest().getConnectionIndex(), server.takeRequest().getConnectionIndex());
    }

    @Test
    void embedsInBatchesAndKeepsOrder() {
        List<String> texts = IntStream.range(0, 450).mapToObj(String::valueOf).toList();
        for (int from = 0; from < 450; from += 200) {
            StringBuilder vectors = new StringBuilder();
            for (int i = from; i < Math.min(from + 200, 450); i++) {
                vectors.append(i == from ? "" : ",").append('"').append(encode(i, 0)).append('"');
            }
            reply("{\"code\":\"0\",\"data\":{\"vectors\":[" + vectors + "]}}");
        }
        List<float[]> result = client.embed(texts, TARGET);
        assertEquals(450, result.size());
        assertEquals(449f, result.get(449)[0]);
        assertEquals(3, server.getRequestCount());
    }

    @Test
    void rejectsAWrongNumberOrSizeOfVectors() {
        reply("{\"code\":\"0\",\"data\":{\"vectors\":[]}}");
        assertThrows(ServiceException.class, () -> client.embed(List.of("甲"), TARGET));
        reply("{\"code\":\"0\",\"data\":{\"vectors\":[\"" + encode(1, 2, 3) + "\"]}}");
        assertThrows(ServiceException.class, () -> client.embed(List.of("甲"), TARGET));
    }

    private List<IngestServiceClient.ChunkResult> process(IngestionSpec spec) {
        return process(IngestionPlan.direct(spec));
    }

    private List<IngestServiceClient.ChunkResult> process(IngestionPlan plan) {
        return client.process(DOC, "text/markdown", "文件内容".getBytes(), plan, TARGET, "http://assets/",
                new IngestServiceClient.Listener() {
                    @Override
                    public void onStep(IngestionStep step) {
                        steps.add(step);
                    }

                    @Override
                    public void onAsset(String key, String mimeType, byte[] content) {
                        assets.add(key + " " + mimeType + " " + new String(content));
                    }
                });
    }

    private void reply(String body) {
        server.enqueue(new MockResponse.Builder().body(body).build());
    }

    private static String chunk(int index, String content, float... vector) {
        return "{\"type\":\"chunk\",\"index\":" + index + ",\"content\":\"" + content + "\",\"embeddingText\":\"" + content
                + "\",\"metadata\":{\"source_file\":\"说明.md\"},\"vector\":\"" + encode(vector) + "\"}\n";
    }

    private static String encode(float... vector) {
        ByteBuffer buffer = ByteBuffer.allocate(vector.length * Float.BYTES).order(ByteOrder.LITTLE_ENDIAN);
        for (float value : vector) {
            buffer.putFloat(value);
        }
        return Base64.getEncoder().encodeToString(buffer.array());
    }
}
