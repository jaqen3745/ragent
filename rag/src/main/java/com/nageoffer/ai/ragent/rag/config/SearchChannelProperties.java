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
import org.springframework.beans.factory.InitializingBean;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * RAG 检索配置
 * <p>
 * 检索漏斗有三段各自独立的预算：
 * 召回扇出 {@link #recallBudget} → Rerank 候选池上限 {@link Fusion#rerankCandidateLimit} → 最终条数 {@link #defaultTopK}，
 * 三者须单调收窄，启动时由 {@link #afterPropertiesSet()} 校验
 */
@Data
@Component
@ConfigurationProperties(prefix = "rag.search")
public class SearchChannelProperties implements InitializingBean {

    /**
     * 意图识别保留意图的最低分，和 agent-py 的 retrieval/intent.py 一致
     */
    private static final double INTENT_MIN_SCORE = 0.35;

    /**
     * 默认最终进 LLM 的条数（检索预算的 contextTopK 段）
     * 即产品语义的 topK；请求可覆盖，未覆盖时用此值
     */
    private int defaultTopK = 10;

    /**
     * 向量召回条数（检索预算的 recallBudget 段），交由下游 Rerank 收窄
     * 须 ≥ defaultTopK（漏斗单调，启动校验）；<=0 时回退 defaultTopK 作兜底守卫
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
     * 校验检索预算的漏斗单调不变式：recallBudget ≥ contextTopK 且 candidateLimit ≥ contextTopK
     * 违反意味着「召回还没最终条数多」或「送进 Rerank 的候选还没最终条数多」，Rerank 无从产出足量结果，
     * 属配置矛盾，启动即失败胜过线上悄悄少召回
     */
    @Override
    public void afterPropertiesSet() {
        int contextTopK = defaultTopK;
        if (contextTopK <= 0) {
            throw new IllegalStateException("rag.search.default-top-k 必须为正数，当前：" + contextTopK);
        }
        int resolvedRecall = resolveRecallBudget(contextTopK);
        if (resolvedRecall < contextTopK) {
            throw new IllegalStateException(String.format(
                    "检索预算漏斗不变式被破坏：recallBudget(%d) < contextTopK(%d)，召回扇出不得小于最终条数，"
                            + "请调大 rag.search.recall-budget 或调小 rag.search.default-top-k",
                    resolvedRecall, contextTopK));
        }
        int candidateLimit = fusion.getRerankCandidateLimit();
        if (candidateLimit > 0 && candidateLimit < contextTopK) {
            throw new IllegalStateException(String.format(
                    "检索预算漏斗不变式被破坏：candidateLimit(%d) < contextTopK(%d)，送入 Rerank 的候选池不得小于最终条数，"
                            + "请调大 rag.search.fusion.rerank-candidate-limit 或调小 rag.search.default-top-k",
                    candidateLimit, contextTopK));
        }
        if (scope.getMinIntentScore() < INTENT_MIN_SCORE) {
            throw new IllegalStateException(String.format(
                    "rag.search.scope.min-intent-score(%s) 低于上游意图过滤下限 INTENT_MIN_SCORE(%s)，该配置不会产生任何效果，"
                            + "请调高此值，或先下调 INTENT_MIN_SCORE",
                    scope.getMinIntentScore(), INTENT_MIN_SCORE));
        }
        // 作用域的两道闸门必须真的串联：意图先被 min-intent-score 过滤，存活的分数恒 >= 它，
        // 阈值若不高于最低分，「低置信退化为全局」这条兜底路就永不触发
        double confidenceThreshold = scope.getConfidenceThreshold();
        if (confidenceThreshold <= scope.getMinIntentScore() || confidenceThreshold > 1) {
            throw new IllegalStateException(String.format(
                    "rag.search.scope.confidence-threshold(%s) 必须落在 (min-intent-score(%s), 1] 内："
                            + "不高于最低分则「低置信退化为全局」永不触发，大于 1 则「高置信收窄到命中库」永不触发（意图分按 0~1 输出），"
                            + "两者都会让一整条作用域分支连同补充路一起变成死代码",
                    confidenceThreshold, scope.getMinIntentScore()));
        }
        double supplementRatio = scope.getSupplementRatio();
        if (Double.isNaN(supplementRatio) || supplementRatio >= 1) {
            throw new IllegalStateException(String.format(
                    "rag.search.scope.supplement-ratio(%s) 必须小于 1：该比例是从主路划给补充路的份额，"
                            + "取到 1 等于把高置信命中库的名额清零，与「定向优先、补充兜底」相反；关闭补充路请填 0",
                    supplementRatio));
        }
        // 精排分按 0~1 输出，下限高于 1 则全部证据被丢，表现与「库里没料」一致，线上无从分辨
        double minRerankScore = evidence.getMinRerankScore();
        if (Double.isNaN(minRerankScore) || minRerankScore > 1) {
            throw new IllegalStateException(String.format(
                    "rag.search.evidence.min-rerank-score(%s) 必须 <=1：精排分按 0~1 输出，"
                            + "高于 1 会让全部证据被闸门丢弃、KB 侧恒为空；关闭闸门请填 0",
                    minRerankScore));
        }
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
         * 意图识别已按 {@link #INTENT_MIN_SCORE} 过滤过一道，
         * 故此值低于该常量时不产生任何效果，启动即校验（见 {@link #afterPropertiesSet()}）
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
         * 取值须 <1（启动校验）：取满 1 等于把主路名额清零，与设计意图相反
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
