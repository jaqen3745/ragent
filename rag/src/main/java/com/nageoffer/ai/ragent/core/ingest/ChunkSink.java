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


import java.util.List;

/**
 * 分块要写到哪里：一个实现对应一处，目前是关系库和向量库
 * <p>
 * {@link ChunkIndexWriter} 在一个事务里依次写，先后由 {@code @Order} 决定
 */
public interface ChunkSink {

    /**
     * 用给定的块整体替换该文档已有的块，空列表表示该文档不产生任何块
     */
    void replaceDocument(VectorTarget target, DocumentRef doc, List<EmbeddedChunk> chunks);

    /**
     * 清除该文档的全部块
     */
    void deleteDocument(VectorTarget target, DocumentRef doc);
}
