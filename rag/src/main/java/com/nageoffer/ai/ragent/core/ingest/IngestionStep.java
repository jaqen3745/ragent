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

import com.fasterxml.jackson.annotation.JsonInclude;

import java.util.Map;

/**
 * 入库的一步，写进分块日志给用户看
 *
 * @param name    parse 解析、enhance 全文加工、chunk 分块、enrich 分块加工、embed 向量化、persist 写库
 * @param status  success / failed / skipped
 * @param message 做了什么，或者为什么失败、为什么跳过
 * @param sample  加工结果的样例，没有就是 null
 */
@JsonInclude(JsonInclude.Include.NON_NULL)
public record IngestionStep(String name, String status, long durationMs, String message, Map<String, Object> sample) {

    public static final String PARSE = "parse";
    public static final String CHUNK = "chunk";
    public static final String EMBED = "embed";
    public static final String PERSIST = "persist";

    public static IngestionStep persisted(long durationMs) {
        return new IngestionStep(PERSIST, "success", durationMs, "", null);
    }
}
