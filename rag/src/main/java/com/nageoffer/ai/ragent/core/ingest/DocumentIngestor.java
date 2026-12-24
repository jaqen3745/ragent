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

import cn.hutool.core.util.IdUtil;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.rag.service.FileStorageService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.function.Consumer;

/**
 * 把一份文件入库：识别类型 → 交给入库服务解析、分块、向量化 → 存图片 → 一个事务里替换掉旧的分块 → 清掉不用的图片
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class DocumentIngestor {

    private final IngestServiceClient ingestServiceClient;
    private final FileStorageService fileStorageService;
    private final ChunkIndexWriter chunkIndexWriter;

    /**
     * @param storedName 带原扩展名的文件名，只用来识别类型。文档名用户能改，扩展名可能已经没了
     * @param onStep     每做完一步回调一次，失败的那一步也会回调
     */
    public IngestionOutcome run(DocumentRef doc, String storedName, byte[] bytes, IngestionPlan plan, VectorTarget target,
                                Consumer<IngestionStep> onStep) {
        if (bytes == null || bytes.length == 0) {
            throw new ClientException("文件内容为空");
        }
        String mimeType = MimeTypeDetector.detect(bytes, storedName);
        if (!StringUtils.hasText(mimeType)) {
            throw new ClientException("无法识别文件类型：" + doc.filename());
        }

        Set<String> assets = new HashSet<>();
        List<EmbeddedChunk> chunks = ingestServiceClient.process(doc, mimeType, bytes, plan, target,
                fileStorageService.assetBaseUrl(), new IngestServiceClient.Listener() {
                    @Override
                    public void onStep(IngestionStep step) {
                        onStep.accept(step);
                    }

                    @Override
                    public void onAsset(String key, String assetMimeType, byte[] content) {
                        fileStorageService.putAsset(key, content, assetMimeType);
                        assets.add(key);
                    }
                }).stream().map(each -> new EmbeddedChunk(IdUtil.getSnowflakeNextIdStr(), each.index(), each.content(),
                each.embeddingText(), each.metadata(), each.embedding())).toList();

        long start = System.currentTimeMillis();
        chunkIndexWriter.replaceDocument(target, doc, chunks);
        deleteUnusedAssets(doc.docId(), assets);
        onStep.accept(IngestionStep.persisted(System.currentTimeMillis() - start));
        return new IngestionOutcome(mimeType, chunks.size());
    }

    /**
     * 新的分块已经写好，以前的图片没人用了。清理失败不影响入库，下次分块时会再清一遍
     */
    private void deleteUnusedAssets(String docId, Set<String> keep) {
        try {
            fileStorageService.deleteAssets(docId, keep);
        } catch (Exception e) {
            log.warn("清理不用的图片失败, docId={}", docId, e);
        }
    }
}
