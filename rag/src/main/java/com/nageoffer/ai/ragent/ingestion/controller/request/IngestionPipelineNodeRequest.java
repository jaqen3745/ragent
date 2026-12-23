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

package com.nageoffer.ai.ragent.ingestion.controller.request;

import lombok.Data;

import java.util.Map;

/**
 * 数据通道里一个步骤的配置
 * <p>
 * 不能用 JsonNode：接口收发用的是 Jackson 3，认不得 Jackson 2 的类型
 */
@Data
public class IngestionPipelineNodeRequest {

    /**
     * parser 解析、enhancer 全文加工、chunker 分块、enricher 分块加工
     */
    private String nodeType;

    /**
     * 各步骤的参数不同：解析是 allowedTypes 和 parseProfile，分块和“直接分块”的参数一样，
     * 两步加工见 agent-py 的 {@code ragent_ingest/spec.py}
     */
    private Map<String, Object> settings;

    /**
     * 执行条件，只有两步加工有，不满足就跳过这一步
     */
    private Object condition;
}
