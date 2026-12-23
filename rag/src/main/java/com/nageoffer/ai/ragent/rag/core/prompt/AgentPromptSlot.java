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

package com.nageoffer.ai.ragent.rag.core.prompt;

import lombok.Getter;

import java.util.Arrays;
import java.util.Optional;
import java.util.Set;

/**
 * 智能体提示词槽位，是槽位元数据的唯一权威源。内容由 agent-py 直接从 t_agent_prompt 读
 */
@Getter
public enum AgentPromptSlot {

    AGENT_MAIN("Agent人设", Set.of(), null),

    /**
     * 不进对话消息：随工具定义下发，模型在调用前就要读懂
     */
    KNOWLEDGE_TOOL_DESCRIPTION("知识库问答", Set.of(),
            "这段是发给主 Agent 的知识库工具声明，工具返回资料原文：写清这个库覆盖哪类问题、返回什么格式、"
                    + "主 Agent 怎么读资料作答；资料边界守多严写在 Agent人设里"),

    AGENT_CONTEXT_COMPACTION("Agent上下文压缩", Set.of("{summary_max_chars}"),
            "产物会以历史消息的身份回填进后续每一轮，而被它替代的原文届时已经删除；"
                    + "要求写清调用过哪些工具、得到什么结论、还剩什么没做，不必在这里规定回答风格"),

    AGENT_MEMORY_EXTRACTION("长期记忆抽取", Set.of("{memory_max_chars}"),
            "作为系统消息发送，已有记忆与带真实 id、时间的原始消息序列化成一个 JSON 对象作为一条用户消息传入，主动整理与后台学习共用；"
                    + "产物是 ADD/UPDATE/DELETE 决策加 explanation 的 JSON 对象，决策由代码校验后写库，任何一条不合法整批作废，explanation 交给主 Agent 作回答依据；"
                    + "写清什么该记、什么不该记、怎么指认已有条目与来源、表达先后怎么比、清空怎么折算成逐条删除，不要在这里规定回答风格"),

    /**
     * 同 KNOWLEDGE_TOOL_DESCRIPTION：随工具定义下发，模型在调用前就要读懂
     */
    AGENT_MEMORY_TOOL_DESCRIPTION("记忆整理工具声明", Set.of(),
            "模型靠它判断这轮要不要整理记忆，此时还看不到整理结果；"
                    + "「记住」「忘掉」「清空全部」三类场景都要写到，具体记什么忘什么由抽取环节判断");

    private final String displayName;

    /**
     * 必须出现的占位符，缺失会让下游规则静默失效，故在保存时拒绝
     */
    private final Set<String> requiredPlaceholders;

    /**
     * 编辑器上方的写法提醒，仅当这段文字的用法不同于普通提示词时才写，其余槽位为 null
     */
    private final String editorHint;

    AgentPromptSlot(String displayName, Set<String> requiredPlaceholders, String editorHint) {
        this.displayName = displayName;
        this.requiredPlaceholders = requiredPlaceholders;
        this.editorHint = editorHint;
    }

    public static Optional<AgentPromptSlot> find(String key) {
        return Arrays.stream(values())
                .filter(slot -> slot.name().equalsIgnoreCase(key))
                .findFirst();
    }
}
