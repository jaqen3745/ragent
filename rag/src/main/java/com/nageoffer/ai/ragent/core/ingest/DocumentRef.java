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

/**
 * 正在入库的是哪份文档
 *
 * @param docId    文档 ID
 * @param kbId     所属知识库 ID，决定关系库归属
 * @param filename 文档名，用户能改，只用来溯源，可为空（删除路径不需要）
 */
public record DocumentRef(String docId, String kbId, String filename) {

    public DocumentRef {
        if (docId == null || docId.isBlank()) {
            throw new IllegalArgumentException("docId 不能为空");
        }
        if (kbId == null || kbId.isBlank()) {
            throw new IllegalArgumentException("kbId 不能为空，docId=" + docId);
        }
    }

    /**
     * 删除路径用：不需要文件名
     */
    public static DocumentRef of(String docId, String kbId) {
        return new DocumentRef(docId, kbId, null);
    }
}
