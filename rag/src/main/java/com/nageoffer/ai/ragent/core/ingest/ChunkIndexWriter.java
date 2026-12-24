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

import com.nageoffer.ai.ragent.knowledge.config.KnowledgeTaskProperties;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionOperations;

import java.util.List;
import java.util.concurrent.Semaphore;

/**
 * 在一个事务里把分块写到所有地方，要多写一处就加一个 {@link ChunkSink} 实现
 */
@Slf4j
@Component
public class ChunkIndexWriter {

    private final List<ChunkSink> sinks;
    private final TransactionOperations transactionOperations;
    private final Semaphore writeSlots;

    public ChunkIndexWriter(List<ChunkSink> sinks, TransactionOperations transactionOperations, KnowledgeTaskProperties properties) {
        this.sinks = sinks;
        this.transactionOperations = transactionOperations;
        this.writeSlots = new Semaphore(properties.getWriteConcurrency(), true);
    }

    /**
     * 整体替换该文档的块：全部落点在同一个事务里。同时写的篇数有限，拿到名额才开事务，排队时不占数据库连接
     */
    public void replaceDocument(VectorTarget target, DocumentRef doc, List<EmbeddedChunk> chunks) {
        writeSlots.acquireUninterruptibly();
        try {
            transactionOperations.executeWithoutResult(status ->
                    sinks.forEach(sink -> sink.replaceDocument(target, doc, chunks)));
        } finally {
            writeSlots.release();
        }
        log.info("块索引写入完成 docId={} 分区={} 块数={} 落点数={}",
                doc.docId(), target.partition(), chunks.size(), sinks.size());
    }

    public void deleteDocument(VectorTarget target, DocumentRef doc) {
        transactionOperations.executeWithoutResult(status ->
                sinks.forEach(sink -> sink.deleteDocument(target, doc)));
    }
}
