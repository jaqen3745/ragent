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

/**
 * 领到手的一条后台任务
 *
 * @param type     任务类型，对应一个 {@link KnowledgeTaskHandler}
 * @param bizId    业务对象 ID，同一类型下一个对象最多一条任务
 * @param payload  处理时要用、但到时可能已经查不到的数据
 * @param operator 触发人用户名
 * @param attempts 第几次处理，从 1 开始
 * @param token    本次领取的凭证，任务被别人接手后就失效
 */
public record KnowledgeTask(String type, String bizId, String payload, String operator, int attempts, String token) {
}
