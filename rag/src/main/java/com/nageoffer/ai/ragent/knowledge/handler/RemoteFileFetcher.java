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

import com.nageoffer.ai.ragent.core.ingest.MimeTypeDetector;
import com.nageoffer.ai.ragent.core.ingest.SupportedFileTypes;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.framework.exception.ServiceException;
import com.nageoffer.ai.ragent.ingestion.util.HttpClientHelper;
import com.nageoffer.ai.ragent.rag.dto.StoredFileDTO;
import com.nageoffer.ai.ragent.rag.service.FileStorageService;
import com.nageoffer.ai.ragent.rag.util.DisplayType;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.FileSystemResource;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import org.springframework.util.unit.DataSize;

import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.security.DigestInputStream;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.Locale;
import java.util.Set;
import java.util.stream.Stream;

/**
 * 远程文件拉取服务
 * 先用 HEAD 看有没有变，再下载到临时文件
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class RemoteFileFetcher {

    private static final Set<String> VAGUE_TYPES = Set.of("application/octet-stream", "text/plain");

    private final HttpClientHelper httpClientHelper;
    private final FileStorageService fileStorageService;

    @Value("${spring.servlet.multipart.max-file-size:50MB}")
    private DataSize maxFileSize;

    /**
     * 抓取并存下来，新建文档和改来源地址时用
     */
    public StoredFileDTO fetchAndStore(String bucketName, String url) {
        try (RemoteFetchResult fetched = fetchIfChanged(url, null, null, null, "remote-file")) {
            return store(bucketName, fetched);
        }
    }

    public StoredFileDTO store(String bucketName, RemoteFetchResult fetched) {
        try (InputStream content = Files.newInputStream(fetched.tempFile())) {
            return fileStorageService.upload(bucketName, content, fetched.size(), fetched.fileName(), fetched.contentType());
        } catch (IOException e) {
            throw new ServiceException("保存抓取的文件失败: " + e.getMessage());
        }
    }

    /**
     * 抓取到临时文件，和上次一样的就不抓。上次的记录都不传，就一定会抓
     * 返回的 RemoteFetchResult 实现了 AutoCloseable，调用方必须用 try-with-resources 管理生命周期
     */
    public RemoteFetchResult fetchIfChanged(String url, String lastEtag, String lastModified,
                                            String lastContentHash, String fallbackFileName) {
        url = url.trim();
        HttpClientHelper.HttpHeadResponse head = tryHead(url);
        if (head != null) {
            String etag = trimOrNull(head.etag());
            String headLastModified = trimOrNull(head.lastModified());
            String previousEtag = trimOrNull(lastEtag);
            boolean unchanged = etag != null && previousEtag != null
                    ? etag.equals(previousEtag)
                    : headLastModified != null && headLastModified.equals(trimOrNull(lastModified));
            if (unchanged) {
                return RemoteFetchResult.skipped("远程文件未变化", etag, headLastModified, lastContentHash);
            }
        }

        Path tempFile = null;
        try (HttpClientHelper.HttpFetchStream response = httpClientHelper.openStream(url, maxFileSize.toBytes())) {
            tempFile = Files.createTempFile("knowledge-remote-", ".tmp");
            // 源站说的大小不一定准，以实际读到的为准
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            long size = Files.copy(new DigestInputStream(response.bodyStream(), digest), tempFile, StandardCopyOption.REPLACE_EXISTING);
            if (size == 0) {
                throw new ClientException("远程文件内容为空");
            }

            String hash = HexFormat.of().formatHex(digest.digest());
            String etag = firstHasText(response.etag(), head == null ? null : head.etag());
            String fetchLastModified = firstHasText(response.lastModified(), head == null ? null : head.lastModified());
            if (hash.equals(trimOrNull(lastContentHash))) {
                deleteQuietly(tempFile);
                return RemoteFetchResult.skipped("内容哈希未变化", etag, fetchLastModified, hash);
            }

            String fileName = firstHasText(response.fileName(), head == null ? null : head.fileName(), fallbackFileName);
            String declared = firstHasText(response.contentType(), head == null ? null : head.contentType());
            return RemoteFetchResult.changed(tempFile, size, detectType(tempFile, fileName, declared),
                    fileName, hash, etag, fetchLastModified);
        } catch (IOException | NoSuchAlgorithmException e) {
            deleteQuietly(tempFile);
            throw new ServiceException("远程文件拉取失败: " + e.getMessage());
        } catch (RuntimeException e) {
            deleteQuietly(tempFile);
            throw e;
        }
    }

    /**
     * 和本地上传一样按内容和文件名识别，源站说的经常不准，比如对所有文件都说 octet-stream。
     * 只有内容看不出具体类型、文件名也帮不上忙时才听它的
     */
    private static String detectType(Path file, String fileName, String declared) {
        String detected = MimeTypeDetector.detect(new FileSystemResource(file), fileName);
        boolean vague = VAGUE_TYPES.contains(detected) && DisplayType.of(fileName, null) == DisplayType.OTHER;
        return vague && SupportedFileTypes.contains(declared) ? declared.split(";", 2)[0].trim().toLowerCase(Locale.ROOT) : detected;
    }

    private HttpClientHelper.HttpHeadResponse tryHead(String url) {
        try {
            return httpClientHelper.head(url);
        } catch (Exception e) {
            log.debug("HEAD 获取失败，改为直接下载: {}", url, e);
            return null;
        }
    }

    private static void deleteQuietly(Path tempFile) {
        if (tempFile != null) {
            try {
                Files.deleteIfExists(tempFile);
            } catch (IOException e) {
                log.warn("删除临时文件失败: {}", tempFile, e);
            }
        }
    }

    private static String firstHasText(String... values) {
        return Stream.of(values).filter(StringUtils::hasText).map(String::trim).findFirst().orElse(null);
    }

    private static String trimOrNull(String value) {
        return StringUtils.hasText(value) ? value.trim() : null;
    }

    public static final class RemoteFetchResult implements AutoCloseable {

        private final boolean changed;
        private Path tempFile;
        private final long size;
        private final String contentType;
        private final String fileName;
        private final String contentHash;
        private final String etag;
        private final String lastModified;
        private final String message;

        private RemoteFetchResult(boolean changed, Path tempFile, long size, String contentType,
                                  String fileName, String contentHash, String etag,
                                  String lastModified, String message) {
            this.changed = changed;
            this.tempFile = tempFile;
            this.size = size;
            this.contentType = contentType;
            this.fileName = fileName;
            this.contentHash = contentHash;
            this.etag = etag;
            this.lastModified = lastModified;
            this.message = message;
        }

        public static RemoteFetchResult skipped(String message, String etag, String lastModified, String contentHash) {
            return new RemoteFetchResult(false, null, 0, null, null, contentHash, etag, lastModified, message);
        }

        public static RemoteFetchResult changed(Path tempFile, long size, String contentType, String fileName,
                                                 String contentHash, String etag, String lastModified) {
            return new RemoteFetchResult(true, tempFile, size, contentType, fileName, contentHash, etag, lastModified, null);
        }

        public boolean changed() { return changed; }
        public Path tempFile() { return tempFile; }
        public long size() { return size; }
        public String contentType() { return contentType; }
        public String fileName() { return fileName; }
        public String contentHash() { return contentHash; }
        public String etag() { return etag; }
        public String lastModified() { return lastModified; }
        public String message() { return message; }

        @Override
        public void close() {
            deleteQuietly(tempFile);
            tempFile = null;
        }
    }
}
