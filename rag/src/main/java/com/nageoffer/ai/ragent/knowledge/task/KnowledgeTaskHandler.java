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

package com.nageoffer.ai.ragent.knowledge.task;

import java.time.Duration;

/**
 * 一类后台任务怎么处理
 * <p>
 * 服务崩溃后任务会被重新领取，所以 {@link #handle} 必须能重复执行
 */
public interface KnowledgeTaskHandler {

    String type();

    /**
     * 最多处理几次，包括第一次和崩溃后重新领取的
     */
    int maxAttempts();

    /**
     * 第 attempts 次失败后隔多久再试
     */
    Duration retryDelay(int attempts);

    /**
     * 抛异常即失败。参数类错误（ClientException）重试也没用，直接放弃，其他异常按次数重试
     */
    void handle(KnowledgeTask task);

    /**
     * 不再重试时调用，和任务状态在同一个事务里
     *
     * @param error 最后一次失败的原因
     */
    default void onGiveUp(KnowledgeTask task, String error) {
    }
}
