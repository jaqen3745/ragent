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

package com.nageoffer.ai.ragent.rag.config;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * 召回条数没配时取最终条数，设置页按它显示
 */
class SearchChannelPropertiesTest {

    @Test
    @DisplayName("recallBudget 默认取绝对值，=0 时回退 contextTopK，>0 用显式值")
    void resolveRecallBudget() {
        SearchChannelProperties props = new SearchChannelProperties();
        assertEquals(20, props.resolveRecallBudget(10), "默认 recall-budget=20 为绝对每通道召回条数");

        props.setRecallBudget(0);
        assertEquals(10, props.resolveRecallBudget(10), "recall-budget=0 应回退到 contextTopK 作兜底守卫");

        props.setRecallBudget(30);
        assertEquals(30, props.resolveRecallBudget(10), "显式 recall-budget 应优先");
    }
}
