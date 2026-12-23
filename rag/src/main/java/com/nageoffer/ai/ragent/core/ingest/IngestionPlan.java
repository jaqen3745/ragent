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

import com.fasterxml.jackson.databind.JsonNode;

/**
 * 一份文档怎么处理
 *
 * @param processing 数据通道比直接分块多出来的部分：允许的文件类型和两步模型加工，直接分块时为 null。
 *                   内容由 agent-py 的 {@code ragent_ingest/spec.py} 定义和校验，Java 只转交
 */
public record IngestionPlan(IngestionSpec spec, JsonNode processing) {

    public static IngestionPlan direct(IngestionSpec spec) {
        return new IngestionPlan(spec, null);
    }
}
