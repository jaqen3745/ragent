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

package com.nageoffer.ai.ragent.ingestion;

import com.nageoffer.ai.ragent.framework.exception.ClientException;
import lombok.Getter;
import lombok.RequiredArgsConstructor;

/**
 * 数据通道里可以配置的步骤，按这里的顺序执行，每种最多一个
 */
@Getter
@RequiredArgsConstructor
public enum IngestionNodeType {

    PARSER("parser", "解析"),
    ENHANCER("enhancer", "全文加工"),
    CHUNKER("chunker", "分块"),
    ENRICHER("enricher", "分块加工");

    private final String value;
    private final String label;

    public static IngestionNodeType fromValue(String value) {
        for (IngestionNodeType type : values()) {
            if (type.value.equalsIgnoreCase(value)) {
                return type;
            }
        }
        throw new ClientException("数据通道没有这种步骤：" + value);
    }
}
