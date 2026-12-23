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

import java.util.Map;

/**
 * 带向量的分块，写库用
 *
 * @param index         在文档里的序号，从 0 开始
 * @param content       正文，展示和回答都用它
 * @param embeddingText 用来算向量的文本，比正文多出章节路径等内容，不展示
 * @param metadata      来源、图片等附加信息，存进向量表
 */
public record EmbeddedChunk(String chunkId, int index, String content, String embeddingText,
                            Map<String, Object> metadata, float[] embedding) {

    public EmbeddedChunk {
        metadata = metadata == null ? Map.of() : metadata;
        if (embedding == null || embedding.length == 0) {
            throw new IllegalArgumentException("向量不能为空，chunkId=" + chunkId);
        }
    }
}
