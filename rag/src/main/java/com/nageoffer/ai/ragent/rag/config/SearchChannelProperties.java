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

import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * RAG 检索配置
 * <p>
 * 检索漏斗有三段各自独立的预算：
 * 召回扇出 {@link #recallBudget} → Rerank 候选池上限 {@link Fusion#rerankCandidateLimit} → 最终条数 {@link #defaultTopK}，
 * 三者须单调收窄。真正做检索、检查这些值的是 agent-py，这里只给系统设置页显示
 */
@Data
@Component
@ConfigurationProperties(prefix = "rag.search")
public class SearchChannelProperties {

    /**
     * 默认最终进 LLM 的条数（检索预算的 contextTopK 段）
     * 即产品语义的 topK；请求可覆盖，未覆盖时用此值
     */
    private int defaultTopK = 10;

    /**
     * 向量召回条数（检索预算的 recallBudget 段），交由下游 Rerank 收窄
     * 须 ≥ defaultTopK；<=0 时回退 defaultTopK
     */
    private int recallBudget = 20;

    /**
     * 检索作用域配置
     * 决定「本次请求该看哪些知识库」
     */
    private Scope scope = new Scope();

    /**
     * 检索通道配置
     */
    private Channels channels = new Channels();

    /**
     * 多通道结果融合配置
     */
    private Fusion fusion = new Fusion();

    /**
     * 证据相关性闸门
     * 判定这批证据够不够格进提示词 与查哪些库、用什么模态无关 故与 scope / fusion 平级
     */
    private Evidence evidence = new Evidence();

    /**
     * 精排与回答上下文是否带文档名：精排副本正文前补一行文档名，回答上下文每份资料首行放一次 {@code <doc_name>}
     * 文档名原样取 doc_name，关闭即两处都不带；来源摘录与测评 contexts 保留原文，但进上下文的片段和排名会变
     */
    private boolean includeDocName = true;

    /**
     * 解析召回扇出基数：优先使用显式 recallBudget，未配置（<=0）时回退到最终条数
     */
    public int resolveRecallBudget(int contextTopK) {
        return recallBudget > 0 ? recallBudget : contextTopK;
    }

    /**
     * 检索作用域：本次请求收窄到命中库还是退化为全库，以及给未命中库留多少保底名额
     * <p>
     * 请求级策略而非通道参数——各通道读同一份，关掉任一通道都不影响其余通道的作用域判定
     */
    @Data
    public static class Scope {

        /**
         * 最低意图分数
         * 低于此分数的意图节点会被过滤，不参与「是否收窄作用域」的判定
         * 意图识别已按 0.35 过滤过一道，低于它不产生任何效果
         */
        private double minIntentScore = 0.4;

        /**
         * 意图置信度阈值
         * KB 意图最高分低于此阈值时，各通道退化为全库检索
         */
        private double confidenceThreshold = 0.6;

        /**
         * 补充路候选保底比例
         * 定向时各通道从自身产出额度里划给「未命中库」的份额，兜住意图判错——判错时正确证据只在未命中库里，
         * 与命中库证据拼相关度必然抢不过，故给固定名额而非自由竞争
         * 取值须 <1：取满 1 等于把主路名额清零，与设计意图相反
         * <=0 关闭补充路，退化为纯定向；命中库已覆盖全部有效库时同样不补
         */
        private double supplementRatio = 0.25;
    }

    @Data
    public static class Channels {

        /**
         * 单个子问题检索超时（毫秒），超过按没有结果处理
         */
        private long timeoutMs = 15_000;
    }

    @Data
    public static class Fusion {

        /**
         * Rerank 候选上限：按召回分数只保留前 N 条送去精排，控制成本与延迟
         * <=0 表示不截断（全量送入 Rerank），行业经验值 40~100
         */
        private int rerankCandidateLimit = 40;
    }

    @Data
    public static class Evidence {

        /**
         * 最低精排分 0~1
         * 整批最高分低于此值则整批丢弃 判为没检索到相关内容
         * 与 {@link Scope#confidenceThreshold} 的意图分不是一套量纲 共用会让调证据过滤连带改掉作用域收窄
         * <=0 关闭；无分可读时（精排关闭或降级 noop）放行
         */
        private double minRerankScore = 0.2;
    }
}
