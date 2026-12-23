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

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.nageoffer.ai.ragent.core.chunk.ChunkingService;
import com.nageoffer.ai.ragent.core.chunk.blockaware.BlockAwareChunkerDispatcher;
import com.nageoffer.ai.ragent.core.chunk.blockaware.ChunkPacker;
import com.nageoffer.ai.ragent.core.chunk.blockaware.CodeChunker;
import com.nageoffer.ai.ragent.core.chunk.blockaware.HeadingChunker;
import com.nageoffer.ai.ragent.core.chunk.blockaware.HeadingHandler;
import com.nageoffer.ai.ragent.core.chunk.blockaware.HtmlTableChunker;
import com.nageoffer.ai.ragent.core.chunk.blockaware.ImageChunker;
import com.nageoffer.ai.ragent.core.chunk.blockaware.ListChunker;
import com.nageoffer.ai.ragent.core.chunk.blockaware.ParagraphChunker;
import com.nageoffer.ai.ragent.core.chunk.blockaware.TableChunker;
import com.nageoffer.ai.ragent.core.chunk.model.Chunk;
import com.nageoffer.ai.ragent.core.chunk.model.ChunkBudget;
import com.nageoffer.ai.ragent.core.parser.CsvDocumentParser;
import com.nageoffer.ai.ragent.core.parser.DocumentParser;
import com.nageoffer.ai.ragent.core.parser.MarkdownDocumentParser;
import com.nageoffer.ai.ragent.core.parser.TikaDocumentParser;
import com.nageoffer.ai.ragent.core.parser.excel.ExcelDocumentParser;
import com.nageoffer.ai.ragent.core.parser.image.ImageDocumentParser;
import com.nageoffer.ai.ragent.core.parser.image.ImageParseProperties;
import com.nageoffer.ai.ragent.core.parser.mime.MimeTypeDetector;
import com.nageoffer.ai.ragent.core.parser.mineru.MinerUClient;
import com.nageoffer.ai.ragent.core.parser.mineru.MinerUDocumentParser;
import com.nageoffer.ai.ragent.core.parser.mineru.MinerUPollingExecutor;
import com.nageoffer.ai.ragent.core.parser.mineru.MinerUProperties;
import com.nageoffer.ai.ragent.core.parser.mineru.MinerUResultUnpacker;
import com.nageoffer.ai.ragent.core.parser.model.Block;
import com.nageoffer.ai.ragent.core.parser.registry.ParseProfile;
import com.nageoffer.ai.ragent.core.parser.registry.ParserRegistry;
import com.nageoffer.ai.ragent.infra.vlm.VlmService;
import com.nageoffer.ai.ragent.rag.dto.StoredFileDTO;
import com.nageoffer.ai.ragent.rag.service.FileStorageService;
import com.sun.net.httpserver.HttpServer;
import okhttp3.OkHttpClient;
import org.junit.jupiter.api.Test;
import org.redisson.api.RPermitExpirableSemaphore;
import org.redisson.api.RedissonClient;
import org.springframework.test.util.ReflectionTestUtils;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;
import java.util.zip.GZIPInputStream;
import java.util.zip.GZIPOutputStream;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * 录下 Java 版解析和分块的结果，给 agent-py 的 ragent_ingest 做对比基线
 * <p>
 * 类名不以 Test 结尾，平时不会跑；要录就 {@code -Dtest=IngestBaselineRecorder}。
 * 图片识别、对象存储、MinerU 都是假的：描述固定，图片地址由内容摘要决定，两边才能逐字对比
 */
class IngestBaselineRecorder {

    private static final Path ROOT = Path.of("").toAbsolutePath().getParent();
    private static final Path FIXTURES = ROOT.resolve("agent-py/tests/fixtures/ingest");
    private static final String DOCUMENT_ID = "doc-1";

    private static final Map<String, ChunkBudget> BUDGETS = new LinkedHashMap<>();

    static {
        BUDGETS.put("default", ChunkBudget.defaults());
        BUDGETS.put("tight", new ChunkBudget(300, 60, 5));
        BUDGETS.put("rows", new ChunkBudget(4000, 200, 5));
        BUDGETS.put("strict", new ChunkBudget(512, 64, 20, 1));
        BUDGETS.put("whole", ChunkBudget.wholeDocument());
    }

    private final ObjectMapper mapper = new ObjectMapper().enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS);
    private final List<Map<String, Object>> minerURequests = Collections.synchronizedList(new ArrayList<>());
    private final ChunkingService chunking = new ChunkingService(new BlockAwareChunkerDispatcher(
            new HeadingHandler(), new ChunkPacker(), List.of(new HeadingChunker(), new ParagraphChunker(),
            new TableChunker(), new HtmlTableChunker(), new ImageChunker(), new CodeChunker(), new ListChunker())));

    @Test
    void record() throws Exception {
        byte[] resultZip = Files.readAllBytes(FIXTURES.resolve("files/mineru-result.zip"));
        HttpServer server = startMinerU(resultZip);
        try {
            ParserRegistry registry = registry(server.getAddress().getPort());
            recordFiles(registry);
            recordRandom(registry);
            writeJson(FIXTURES.resolve("java/routes.json"), routes(registry));
        } finally {
            server.stop(0);
        }
    }

    private void recordFiles(ParserRegistry registry) throws Exception {
        Map<String, Object> files = new LinkedHashMap<>();
        for (Path path : samples()) {
            byte[] bytes = Files.readAllBytes(path);
            String name = path.getFileName().toString();
            files.put(ROOT.relativize(path).toString(), describe(registry, name, bytes));
        }
        writeGzip(FIXTURES.resolve("java/files.json.gz"), files);
        writeJson(FIXTURES.resolve("java/mineru_requests.json"), minerURequests.subList(0, 4));
    }

    private Map<String, Object> describe(ParserRegistry registry, String name, byte[] bytes) {
        Map<String, Object> result = new LinkedHashMap<>();
        String mime = MimeTypeDetector.detect(bytes, name);
        result.put("mime", mime);
        if (mime == null || registry.find(mime, ParseProfile.FAST).isEmpty()) {
            return result;
        }
        DocumentParser fast = registry.require(mime, ParseProfile.FAST);
        result.put("fast", parse(fast, name, mime, bytes));
        DocumentParser fidelity = registry.require(mime, ParseProfile.FIDELITY);
        if (fidelity != fast) {
            result.put("fidelity", parse(fidelity, name, mime, bytes));
        }
        return result;
    }

    private Map<String, Object> parse(DocumentParser parser, String name, String mime, byte[] bytes) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("parser", parser.getParserType());
        List<Block> blocks;
        try {
            blocks = parser.parseStructured(bytes, mime, Map.of("sourceFile", name, "documentId", DOCUMENT_ID)).blocks();
        } catch (Exception e) {
            result.put("error", e.getClass().getSimpleName());
            return result;
        }
        result.put("blocks", blocks.stream().map(this::describeBlock).toList());
        Map<String, Object> chunks = new LinkedHashMap<>();
        BUDGETS.forEach((label, budget) -> chunks.put(label, chunking.chunk(blocks, budget).stream().map(chunk -> {
            Map<String, Object> one = new LinkedHashMap<>();
            one.put("content", chunk.content());
            one.put("embeddingText", chunk.embeddingText());
            one.put("outline", chunk.metadata().outlinePath());
            one.put("metadata", chunk.metadata().toMap());
            return one;
        }).toList()));
        result.put("chunks", chunks);
        return result;
    }

    private Map<String, Object> describeBlock(Block block) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("type", block.getClass().getSimpleName());
        Map<?, ?> fields = mapper.convertValue(block, Map.class);
        fields.forEach((key, value) -> {
            if (!"provenance".equals(key)) {
                result.put(String.valueOf(key), value);
            }
        });
        return result;
    }

    /**
     * 随机样本只提交摘要，完整结果留在 agent-py/.work 里排查用
     */
    private void recordRandom(ParserRegistry registry) throws Exception {
        JsonNode cases;
        try (GZIPInputStream in = new GZIPInputStream(Files.newInputStream(FIXTURES.resolve("random.json.gz")))) {
            cases = mapper.readTree(in);
        }
        Map<String, Object> digests = new LinkedHashMap<>();
        Map<String, Object> full = new LinkedHashMap<>();
        for (JsonNode one : cases) {
            String name = one.path("name").asText();
            byte[] bytes = one.path("text").asText().getBytes(StandardCharsets.UTF_8);
            String mime = name.endsWith(".md") ? "text/x-web-markdown" : "text/plain";
            List<Block> blocks = registry.require(mime, ParseProfile.FAST)
                    .parseStructured(bytes, mime, Map.of("sourceFile", name)).blocks();
            Map<String, Object> digest = new LinkedHashMap<>();
            Map<String, Object> details = new LinkedHashMap<>();
            details.put("blocks", blocks.stream().map(this::describeBlock).toList());
            for (Map.Entry<String, ChunkBudget> budget : BUDGETS.entrySet()) {
                List<Chunk> chunks = chunking.chunk(blocks, budget.getValue());
                digest.put(budget.getKey(), chunks.stream().map(IngestBaselineRecorder::digest).toList());
                details.put(budget.getKey(), chunks.stream()
                        .map(chunk -> List.of(chunk.content(), chunk.embeddingText(), chunk.metadata().outlinePath())).toList());
            }
            digests.put(name, digest);
            full.put(name, details);
        }
        writeGzip(FIXTURES.resolve("java/random.json.gz"), digests);
        writeGzip(ROOT.resolve("agent-py/.work/ingest-random-full.json.gz"), full);
    }

    private static String digest(Chunk chunk) {
        return sha256(String.join("\u0000", chunk.content(), chunk.embeddingText(),
                String.join("\u0001", chunk.metadata().outlinePath())).getBytes(StandardCharsets.UTF_8)).substring(0, 12);
    }

    private static List<Path> samples() throws IOException {
        List<Path> result = new ArrayList<>();
        for (Path root : List.of(FIXTURES.resolve("files"), ROOT.resolve("rag/src/test/resources/fixtures/chunking"),
                ROOT.resolve("resources/docs/knowledge"))) {
            try (Stream<Path> paths = Files.walk(root)) {
                paths.filter(Files::isRegularFile).filter(path -> !path.endsWith("README.md")).sorted().forEach(result::add);
            }
        }
        return result;
    }

    /**
     * 每种 MIME 在两个档位下归谁解析
     */
    private Map<String, Object> routes(ParserRegistry registry) {
        Map<String, Object> result = new LinkedHashMap<>();
        for (String mime : List.of("application/pdf", "application/x-pdf", "application/msword", "application/vnd.ms-word",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/vnd.ms-powerpoint",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/vnd.ms-excel",
                "application/x-tika-msoffice", "application/x-tika-ooxml", "text/csv", "application/csv",
                "text/comma-separated-values", "text/x-web-markdown", "text/markdown", "text/x-markdown", "text/plain",
                "text/html", "text/x-python", "application/json", "application/xml", "application/xhtml+xml",
                "application/rtf", "image/png", "image/jpeg", "image/jpg", "image/svg+xml", "image/webp", "application/zip",
                "application/octet-stream", "video/mp4", "Text/HTML; charset=utf-8")) {
            result.put(mime, Stream.of(ParseProfile.FAST, ParseProfile.FIDELITY)
                    .map(profile -> registry.find(mime, profile).map(DocumentParser::getParserType).orElse("")).toList());
        }
        return result;
    }

    private ParserRegistry registry(int minerUPort) throws Exception {
        VlmService vlm = (imageBytes, mime, prompt, maxOutputTokens) -> "  图片内容：" + mime + "\n\n第二段描述。\n";
        FileStorageService storage = mock(FileStorageService.class);
        when(storage.uploadAsset(any(), anyString(), anyString())).thenAnswer(call -> {
            String name = call.getArgument(1);
            // SVG 栅格化的结果两边不一样，内容摘要对不上，单独给固定名字
            String key = name.endsWith(".png") && ((byte[]) call.getArgument(0)).length > 5000
                    ? "large" : sha256(call.getArgument(0)).substring(0, 12);
            return StoredFileDTO.builder().url(key + name.substring(name.lastIndexOf('.'))).build();
        });
        when(storage.getPublicUrl(anyString())).thenAnswer(call -> "http://assets.test/bucket/" + call.getArgument(0));

        MinerUProperties properties = new MinerUProperties();
        properties.setApiUrl("http://127.0.0.1:" + minerUPort + "/api/v4");
        properties.setApiKey("test-key");
        properties.setPollIntervalSeconds(0);
        ImageParseProperties images = new ImageParseProperties();
        MinerUClient client = new MinerUClient(new OkHttpClient(), new ObjectMapper(), properties);
        MinerUPollingExecutor polling = new MinerUPollingExecutor(client, properties);
        ReflectionTestUtils.invokeMethod(polling, "init");
        RPermitExpirableSemaphore semaphore = mock(RPermitExpirableSemaphore.class);
        when(semaphore.tryAcquire(anyLong(), anyLong(), any())).thenReturn("permit");
        when(semaphore.tryRelease(anyString())).thenReturn(true);
        RedissonClient redisson = mock(RedissonClient.class);
        when(redisson.getPermitExpirableSemaphore(anyString())).thenReturn(semaphore);
        return new ParserRegistry(List.of(new MarkdownDocumentParser(), new CsvDocumentParser(), new TikaDocumentParser(),
                new ExcelDocumentParser(), new ImageDocumentParser(vlm, storage, images),
                new MinerUDocumentParser(client, polling, new MinerUResultUnpacker(storage, vlm, images), properties, redisson)));
    }

    /**
     * 假 MinerU：第一次查询说还在跑，第二次给结果
     */
    private HttpServer startMinerU(byte[] resultZip) throws IOException {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        String base = "http://127.0.0.1:" + server.getAddress().getPort();
        int[] polls = {0};
        server.createContext("/", exchange -> {
            byte[] body = exchange.getRequestBody().readAllBytes();
            String path = exchange.getRequestURI().getPath();
            Map<String, Object> request = new LinkedHashMap<>();
            request.put("method", exchange.getRequestMethod());
            request.put("path", path);
            request.put("authorization", exchange.getRequestHeaders().getFirst("Authorization"));
            request.put("contentType", exchange.getRequestHeaders().getFirst("Content-Type"));
            request.put("body", path.startsWith("/api/") && body.length > 0 ? mapper.readTree(body) : body.length + " bytes");
            minerURequests.add(request);
            byte[] reply = switch (path) {
                case "/api/v4/file-urls/batch" -> json(Map.of("code", 0, "data",
                        Map.of("batch_id", "batch-1", "file_urls", List.of(base + "/upload/1"))));
                case "/api/v4/extract-results/batch/batch-1" -> json(Map.of("code", 0, "data", Map.of("extract_result",
                        List.of(polls[0]++ % 2 == 0 ? Map.of("state", "running")
                                : Map.of("state", "done", "full_zip_url", base + "/result.zip")))));
                case "/result.zip" -> resultZip;
                default -> new byte[0];
            };
            exchange.sendResponseHeaders(200, reply.length == 0 ? -1 : reply.length);
            try (OutputStream out = exchange.getResponseBody()) {
                out.write(reply);
            }
        });
        server.start();
        return server;
    }

    private byte[] json(Object value) throws IOException {
        return mapper.writeValueAsBytes(value);
    }

    private void writeJson(Path path, Object value) throws IOException {
        Files.createDirectories(path.getParent());
        Files.write(path, mapper.writerWithDefaultPrettyPrinter().writeValueAsBytes(value));
    }

    private void writeGzip(Path path, Object value) throws IOException {
        Files.createDirectories(path.getParent());
        try (OutputStream out = new GZIPOutputStream(Files.newOutputStream(path))) {
            new ByteArrayInputStream(mapper.writeValueAsBytes(value)).transferTo(out);
        }
    }

    private static String sha256(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
