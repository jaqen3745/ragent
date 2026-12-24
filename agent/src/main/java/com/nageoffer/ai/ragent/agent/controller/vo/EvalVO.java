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

package com.nageoffer.ai.ragent.agent.controller.vo;

import java.util.List;

/**
 * 检索评测出参（纯检索证据，无模型作答）
 *
 * @param retrievedDocIds        命中的业务文档 ID，已去重；取去掉扩展名的文档名，对齐评测集 reference_doc_ids
 * @param retrievedChunkIds      命中的分块 ID，已去重
 * @param retrievedContexts      分块正文，与 retrievedChunkIds 按下标对应
 * @param retrievedContextDocIds 每个分块的业务文档 ID，与 retrievedContexts 按下标对应，保留 null、不去重
 * @param hasKb                  是否检索到内容
 * @param subIntents             改写拆分出的子问题
 * @param intentLeafIds          每个子问题得分最高的意图节点，与 subIntents 同序，没有时为 null
 * @param latencyMs              检索耗时（毫秒）
 */
public record EvalVO(
        List<String> retrievedDocIds,
        List<String> retrievedChunkIds,
        List<String> retrievedContexts,
        List<String> retrievedContextDocIds,
        boolean hasKb,
        List<String> subIntents,
        List<String> intentLeafIds,
        long latencyMs
) {
}
