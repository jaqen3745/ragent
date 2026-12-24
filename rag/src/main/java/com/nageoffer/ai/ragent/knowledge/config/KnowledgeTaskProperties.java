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

package com.nageoffer.ai.ragent.knowledge.config;

import jakarta.validation.constraints.Min;
import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.context.annotation.Configuration;
import org.springframework.validation.annotation.Validated;

/**
 * 知识库后台任务配置
 */
@Data
@Validated
@Configuration
@ConfigurationProperties(prefix = "rag.knowledge.task")
public class KnowledgeTaskProperties {

    /**
     * 每个实例同时处理几条
     */
    @Min(1)
    private int concurrency = 20;

    /**
     * 每个实例同时把几篇文档写进数据库。写向量很慢，一起写会占满数据库连接，别的请求就排不上了
     */
    @Min(1)
    private int writeConcurrency = 4;

    /**
     * 多久查一次有没有新任务（毫秒）
     */
    @Min(100)
    private long pollMs = 1000;

    /**
     * 租期（秒）：服务崩溃后，任务最多隔这么久会被重新领取
     */
    @Min(8)
    private long leaseSeconds = 120;
}
