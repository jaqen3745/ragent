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

import com.nageoffer.ai.ragent.knowledge.schedule.DocumentRefresher;
import com.nageoffer.ai.ragent.knowledge.service.KnowledgeDocumentService;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

import java.time.Duration;

/**
 * 文档分块：解析、分块、向量化、入库。定时刷新也走这里，所以一篇文档同时只会有一个在做
 */
@Component
@RequiredArgsConstructor
public class KnowledgeDocumentChunkHandler implements KnowledgeTaskHandler {

    public static final String TYPE = "document_chunk";

    /**
     * 任务的 payload 是它时，先重新抓取文件，内容变了才分块
     */
    public static final String REFRESH = "refresh";

    private final KnowledgeDocumentService documentService;
    private final DocumentRefresher documentRefresher;

    @Override
    public String type() {
        return TYPE;
    }

    @Override
    public int maxAttempts() {
        return 3;
    }

    /**
     * 用户在页面上等着，先隔 10 秒；还不行就隔 60 秒，等过模型连续失败后的 30 秒熔断期
     */
    @Override
    public Duration retryDelay(int attempts) {
        return Duration.ofSeconds(attempts == 1 ? 10 : 60);
    }

    @Override
    public void handle(KnowledgeTask task) {
        if (REFRESH.equals(task.payload())) {
            documentRefresher.refresh(task);
        } else {
            documentService.executeChunk(task.bizId());
        }
    }

    @Override
    public void onGiveUp(KnowledgeTask task, String error) {
        documentService.markChunkFailed(task.bizId());
        if (REFRESH.equals(task.payload())) {
            documentRefresher.recordFailure(task.bizId(), error);
        }
    }
}
