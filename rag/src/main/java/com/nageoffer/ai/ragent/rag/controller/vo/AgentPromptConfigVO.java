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

package com.nageoffer.ai.ragent.rag.controller.vo;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.List;
import java.util.Set;

/**
 * 某智能体的槽位配置，槽位元数据一并下发，前端不再维护第二份映射表
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
@Builder
public class AgentPromptConfigVO {

    private String agentId;

    private String agentName;

    private Boolean builtin;

    /**
     * 内置智能体的名称，控制台文案要指名道姓说清空后沿用谁
     */
    private String defaultAgentName;

    private List<Slot> slots;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    @Builder
    public static class Slot {

        private String slotKey;
        private String displayName;

        /**
         * 编辑器上方的写法提醒，普通提示词无需额外解释故为 null
         */
        private String editorHint;

        private Set<String> requiredPlaceholders;

        /**
         * 本智能体自身配置的内容，空白表示未配置并回落内置
         */
        private String content;
    }
}
