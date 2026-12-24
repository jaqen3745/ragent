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

package com.nageoffer.ai.ragent.knowledge.handler;

import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.ingestion.util.HttpClientHelper;
import com.nageoffer.ai.ragent.knowledge.handler.RemoteFileFetcher.RemoteFetchResult;
import com.nageoffer.ai.ragent.rag.service.FileStorageService;
import mockwebserver3.Dispatcher;
import mockwebserver3.MockResponse;
import mockwebserver3.MockWebServer;
import mockwebserver3.RecordedRequest;
import okhttp3.OkHttpClient;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.util.unit.DataSize;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 对着真的 HTTP 服务抓取
 */
class RemoteFileFetcherTest {

    private static final int LIMIT = 40_000;
    private static final String LAST_MODIFIED = "Tue, 21 Jul 2026 00:00:00 GMT";
    private static final String NEW_CONTENT = "new remote content";

    private final FileStorageService storage = mock(FileStorageService.class);
    private final List<String> methods = new ArrayList<>();
    private MockWebServer server;
    private RemoteFileFetcher fetcher;
    private String url;

    private String etag;
    private String lastModified;
    private String content = NEW_CONTENT;
    /** 源站不说大小 */
    private boolean chunked;

    @BeforeEach
    void start() throws Exception {
        server = new MockWebServer();
        server.setDispatcher(new Dispatcher() {
            @Override
            public MockResponse dispatch(RecordedRequest request) {
                methods.add(request.getMethod());
                MockResponse.Builder response = new MockResponse.Builder().addHeader("Content-Type", "text/plain");
                if (etag != null) {
                    response.addHeader("ETag", etag);
                }
                if (lastModified != null) {
                    response.addHeader("Last-Modified", lastModified);
                }
                if (request.getMethod().equals("GET")) {
                    return (chunked ? response.chunkedBody(content, 1000) : response.body(content)).build();
                }
                return response.build();
            }
        });
        server.start();
        url = "http://127.0.0.1:" + server.getPort() + "/remote.txt";
        fetcher = new RemoteFileFetcher(new HttpClientHelper(new OkHttpClient()), storage);
        ReflectionTestUtils.setField(fetcher, "maxFileSize", DataSize.ofBytes(LIMIT));
    }

    @AfterEach
    void stop() {
        server.close();
    }

    @Test
    void shouldDownloadWhenEtagChangesEvenIfLastModifiedMatches() {
        etag = "etag-v2";
        lastModified = LAST_MODIFIED;
        try (RemoteFetchResult result = fetcher.fetchIfChanged(url, "etag-v1", LAST_MODIFIED, "old-hash", "x")) {
            assertTrue(result.changed());
            assertEquals("etag-v2", result.etag());
            assertEquals("remote.txt", result.fileName());
        }
        assertEquals(List.of("HEAD", "GET"), methods);
    }

    @Test
    void shouldSkipWhenEtagMatchesEvenIfLastModifiedChanges() {
        etag = "etag-v1";
        lastModified = "Tue, 21 Jul 2026 00:00:01 GMT";
        try (RemoteFetchResult result = fetcher.fetchIfChanged(url, "etag-v1", LAST_MODIFIED, "old-hash", "x")) {
            assertFalse(result.changed());
            assertEquals("远程文件未变化", result.message());
        }
        assertEquals(List.of("HEAD"), methods);
    }

    @Test
    void shouldFallbackToLastModifiedWhenEtagCannotBeCompared() {
        lastModified = LAST_MODIFIED;
        try (RemoteFetchResult result = fetcher.fetchIfChanged(url, "etag-v1", LAST_MODIFIED, "old-hash", "x")) {
            assertFalse(result.changed());
            assertEquals("远程文件未变化", result.message());
        }
        assertEquals(List.of("HEAD"), methods);
    }

    @Test
    void shouldDownloadAndUseHashWhenValidatorsAreMissing() throws Exception {
        String hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(NEW_CONTENT.getBytes()));
        try (RemoteFetchResult result = fetcher.fetchIfChanged(url, null, null, hash, "x")) {
            assertFalse(result.changed());
            assertEquals("内容哈希未变化", result.message());
            assertEquals(hash, result.contentHash());
        }
        assertEquals(List.of("HEAD", "GET"), methods);
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void shouldStoreFileOfExactlyTheMaximumSize(boolean unknownSize) {
        chunked = unknownSize;
        content = "a".repeat(LIMIT);
        List<String> stored = new ArrayList<>();
        when(storage.upload(eq("kb"), any(InputStream.class), anyLong(), any(), any())).thenAnswer(call -> {
            stored.add(new String(call.getArgument(1, InputStream.class).readAllBytes(), StandardCharsets.UTF_8));
            return null;
        });
        fetcher.fetchAndStore("kb", " " + url + " ");
        verify(storage).upload(eq("kb"), any(InputStream.class), eq((long) LIMIT), eq("remote.txt"), eq("text/plain"));
        assertEquals(List.of(content), stored);
    }

    /**
     * 报 ClientException，定时刷新才知道重试没用
     */
    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void shouldRejectOneByteMoreAndLeaveNoTempFile(boolean unknownSize) throws Exception {
        chunked = unknownSize;
        String mark = UUID.randomUUID().toString();
        content = mark + "a".repeat(LIMIT + 1 - mark.length());
        ClientException error = assertThrows(ClientException.class, () -> fetcher.fetchAndStore("kb", url));
        assertEquals("远程文件大小超过限制: " + LIMIT + " bytes", error.getMessage());
        verify(storage, never()).upload(any(), any(InputStream.class), anyLong(), any(), any());
        assertEquals(List.of(), tempFilesWith(mark));
    }

    @Test
    void shouldLeaveNoTempFileAfterStoring() throws Exception {
        content = UUID.randomUUID().toString();
        fetcher.fetchAndStore("kb", url);
        assertEquals(List.of(), tempFilesWith(content));
    }

    @Test
    void shouldRejectEmptyFile() {
        content = "";
        assertEquals("远程文件内容为空",
                assertThrows(ClientException.class, () -> fetcher.fetchAndStore("kb", url)).getMessage());
    }

    /**
     * 临时目录是大家共用的，靠内容认出是不是这次留下的
     */
    private static List<Path> tempFilesWith(String mark) throws IOException {
        try (Stream<Path> files = Files.list(Path.of(System.getProperty("java.io.tmpdir")))) {
            return files.filter(file -> file.getFileName().toString().startsWith("knowledge-")).filter(file -> {
                try {
                    return Files.readString(file, StandardCharsets.ISO_8859_1).contains(mark);
                } catch (IOException e) {
                    return false;
                }
            }).toList();
        }
    }
}
