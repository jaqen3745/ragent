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

package com.nageoffer.ai.ragent.rag.service.impl;

import cn.hutool.core.lang.Assert;
import com.nageoffer.ai.ragent.core.ingest.MimeTypeDetector;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.rag.config.RagStorageProperties;
import com.nageoffer.ai.ragent.rag.core.storage.ObjectStorageClient;
import com.nageoffer.ai.ragent.rag.dto.StoredFileDTO;
import com.nageoffer.ai.ragent.rag.service.FileStorageService;
import com.nageoffer.ai.ragent.rag.util.DisplayType;
import lombok.SneakyThrows;
import org.apache.tika.Tika;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;

import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.util.Set;
import java.util.UUID;

/**
 * 文件存储实现
 * <p>
 * 负责 namespace/key 组装、桶的语义归属（私有文档 → kbBucket，公共资产 → assetBucket）、Tika 类型探测
 * 与 {@link StoredFileDTO} 装配，底层裸操作委托给 {@link ObjectStorageClient}；存储引用只保留裸 key，桶是部署级配置常量、不写进数据，改桶名不会令
 * 历史引用失联
 */
@Service
public class DefaultFileStorageService implements FileStorageService {

    private static final Tika TIKA = new Tika();

    private final ObjectStorageClient objectStorageClient;
    private final String kbBucket;
    private final String assetBucket;

    public DefaultFileStorageService(ObjectStorageClient objectStorageClient,
                                     RagStorageProperties properties) {
        this.objectStorageClient = objectStorageClient;
        this.kbBucket = properties.getKbBucket();
        this.assetBucket = properties.getAssetBucket();
    }

    @Override
    @SneakyThrows
    public StoredFileDTO upload(String namespace, MultipartFile file) {
        validateNamespace(namespace);
        Assert.isFalse(file == null || file.isEmpty(), () -> new ClientException("上传文件不能为空"));

        String originalFilename = file.getOriginalFilename();
        long size = file.getSize();

        // TIKA 只读流的前几 KB 来探测类型，不会加载整个文件
        String detectedContentType = MimeTypeDetector.detect(file, originalFilename);

        // MultipartFile.getInputStream() 每次调用都返回新流（从底层临时文件重新打开），无需再创建临时文件
        try (InputStream is = file.getInputStream()) {
            String key = documentKey(namespace, originalFilename);
            objectStorageClient.streamPut(kbBucket, key, is, size, detectedContentType);
            return buildStoredFileDTO(key, originalFilename, detectedContentType, size);
        }
    }

    @Override
    @SneakyThrows
    public StoredFileDTO upload(String namespace, InputStream content, long size, String originalFilename, String contentType) {
        validateNamespace(namespace);
        Assert.notNull(content, "上传内容不能为空");
        Assert.isTrue(size >= 0, "上传内容大小不能小于 0");
        String detected = resolveContentType(originalFilename, contentType);
        String key = documentKey(namespace, originalFilename);
        objectStorageClient.streamPut(kbBucket, key, content, size, detected);
        return buildStoredFileDTO(key, originalFilename, detected, size);
    }

    @Override
    public void putAsset(String key, byte[] content, String contentType) {
        Assert.notBlank(key, "对象 key 不能为空");
        objectStorageClient.streamPut(assetBucket, key, new ByteArrayInputStream(content), content.length, contentType);
    }

    @Override
    public void deleteAssets(String docId, Set<String> keep) {
        Assert.notBlank(docId, "文档 ID 不能为空");
        objectStorageClient.deleteByPrefix(assetBucket, docId + "/", keep);
    }

    @Override
    public InputStream openStream(String key) {
        Assert.notBlank(key, "对象 key 不能为空");
        return objectStorageClient.getObject(kbBucket, key);
    }

    @Override
    public void deleteByUrl(String key) {
        Assert.notBlank(key, "对象 key 不能为空");
        objectStorageClient.deleteObject(kbBucket, key);
    }

    @Override
    public String assetBaseUrl() {
        return objectStorageClient.buildPublicUrl(assetBucket, "");
    }

    @Override
    public void deleteKnowledgeSpace(String namespace) {
        validateNamespace(namespace);
        objectStorageClient.deleteByPrefix(kbBucket, namespace + "/", Set.of());
    }

    /**
     * 组装知识库文档 key：{@code {namespace}/{uuid}.{ext}}
     */
    private String documentKey(String namespace, String originalFilename) {
        return namespace + "/" + randomKey(originalFilename);
    }

    private String extractSuffix(String filename) {
        if (filename == null) return "";
        int idx = filename.lastIndexOf('.');
        return (idx < 0 || idx == filename.length() - 1) ? "" : filename.substring(idx + 1).trim();
    }

    /**
     * 生成随机对象 key：{@code {32位十六进制}.{ext}}，即去掉连字符的 UUID 加原始后缀
     */
    private String randomKey(String originalFilename) {
        String suffix = extractSuffix(originalFilename);
        String key = UUID.randomUUID().toString().replace("-", "");
        return suffix.isBlank() ? key : key + "." + suffix;
    }

    private void validateNamespace(String namespace) {
        Assert.notBlank(namespace, "namespace 不能为空");
    }

    private StoredFileDTO buildStoredFileDTO(String url, String originalFilename,
                                             String contentType, long size) {
        // 展示标签唯一产生点：扩展名优先，取值集合封闭
        String detectedType = DisplayType.of(originalFilename, contentType).getCode();
        return StoredFileDTO.builder()
                .url(url)
                .detectedType(detectedType)
                .mimeType(contentType)
                .size(size)
                .originalFilename(originalFilename)
                .build();
    }

    private String resolveContentType(String originalFilename, String contentType) {
        if (contentType != null && !contentType.isBlank()) return contentType;
        if (originalFilename != null && !originalFilename.isBlank()) return TIKA.detect(originalFilename);
        return null;
    }
}
