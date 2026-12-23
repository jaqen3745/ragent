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

package com.nageoffer.ai.ragent.knowledge.task;

import com.nageoffer.ai.ragent.framework.exception.ServiceException;
import com.nageoffer.ai.ragent.rag.core.graph.LightRagClient;
import com.nageoffer.ai.ragent.rag.core.vector.VectorStoreService;
import com.nageoffer.ai.ragent.rag.service.FileStorageService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.time.Duration;

/**
 * 删知识库后清理它的向量、存储目录和图谱。payload 是知识库的 collection 名
 * <p>
 * 各项互不影响，有一项失败就整体重试；每一项都能重复执行
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class KnowledgeBaseCleanupHandler implements KnowledgeTaskHandler {

    public static final String TYPE = "knowledge_base_cleanup";

    private final VectorStoreService vectorStoreService;
    private final FileStorageService fileStorageService;
    /**
     * 图谱客户端惰性解析：rag.graph.type=none 时无该 bean，getIfAvailable() 返回 null 即跳过图谱清理
     */
    private final ObjectProvider<LightRagClient> lightRagClientProvider;

    @Override
    public String type() {
        return TYPE;
    }

    @Override
    public int maxAttempts() {
        return 10;
    }

    /**
     * 没人等，间隔逐次翻倍：30 秒、1 分钟……最长 30 分钟
     */
    @Override
    public Duration retryDelay(int attempts) {
        return Duration.ofSeconds(Math.min(30L << (attempts - 1), 1800));
    }

    @Override
    public void handle(KnowledgeTask task) {
        String collectionName = task.payload();
        boolean ok = attempt("向量", collectionName, () -> vectorStoreService.deleteCollection(collectionName));
        ok &= attempt("存储目录", collectionName, () -> fileStorageService.deleteKnowledgeSpace(collectionName));
        LightRagClient lightRagClient = lightRagClientProvider.getIfAvailable();
        if (lightRagClient != null) {
            ok &= attempt("图谱", collectionName, () -> lightRagClient.deleteByCollection(collectionName));
        }
        if (!ok) {
            throw new ServiceException("知识库清理有失败项: " + collectionName);
        }
    }

    private static boolean attempt(String what, String collectionName, Runnable action) {
        try {
            action.run();
            return true;
        } catch (Exception e) {
            log.error("清理知识库{}失败, collectionName={}", what, collectionName, e);
            return false;
        }
    }
}
