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

package com.nageoffer.ai.ragent.agent.service.handler;

import cn.hutool.core.util.IdUtil;
import com.nageoffer.ai.ragent.agent.config.AgentProperties;
import com.nageoffer.ai.ragent.agent.config.ConditionalOnAgentEngine;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.redisson.api.RLock;
import org.redisson.api.RedissonClient;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CompletionException;

/**
 * Agent 入口限流：同一会话互斥，限制单用户和全局同时运行的会话数
 */
@Slf4j
@Component
@ConditionalOnAgentEngine
@RequiredArgsConstructor
public class AgentRunGate {

    private static final String CONVERSATION_KEY_PREFIX = "ragent:agent:run-lock:";
    private static final String USER_PERMIT_KEY_PREFIX = "ragent:agent:run-permit:";
    private static final String GLOBAL_PERMIT_KEY_PREFIX = "ragent:agent:global-permit:";

    private final RedissonClient redissonClient;
    private final AgentProperties agentProperties;

    public Runnable acquire(String userId, String taskId, String conversationId) {
        long owner = Long.parseLong(taskId);
        List<RLock> held = new ArrayList<>();
        Runnable release = () -> held.forEach(lock -> unlock(lock, owner));
        try {
            held.add(lockConversation(userId, conversationId, owner));
            held.add(0, acquirePermit(USER_PERMIT_KEY_PREFIX + userId + ":", agentProperties.getMaxConcurrentRunsPerUser(),
                    owner, "并发会话已达上限，请稍后重试"));
            held.add(0, acquirePermit(GLOBAL_PERMIT_KEY_PREFIX, agentProperties.getMaxConcurrentRuns(),
                    owner, "系统繁忙，请稍后再试"));
            return release;
        } catch (RuntimeException | Error e) {
            release.run();
            throw e;
        }
    }

    /**
     * 从 0 号起找一个空名额。名额是带看门狗的锁，进程崩溃后自动过期，不会漏还
     */
    private RLock acquirePermit(String keyPrefix, int limit, long owner, String fullMessage) {
        for (int slot = 0; slot < limit; slot++) {
            RLock permit = redissonClient.getLock(keyPrefix + slot);
            if (tryAcquire(permit, owner)) {
                return permit;
            }
        }
        throw new ClientException(fullMessage);
    }

    public Runnable acquireConversation(String userId, String conversationId) {
        long owner = IdUtil.getSnowflakeNextId();
        RLock conversation = lockConversation(userId, conversationId, owner);
        return () -> unlock(conversation, owner);
    }

    private RLock lockConversation(String userId, String conversationId, long owner) {
        RLock conversation = redissonClient.getLock(CONVERSATION_KEY_PREFIX + userId + ":" + conversationId);
        if (!tryAcquire(conversation, owner)) {
            throw new ClientException("当前会话正在处理中，请稍后重试");
        }
        return conversation;
    }

    private boolean tryAcquire(RLock lock, long owner) {
        return lock.tryLockAsync(owner).toCompletableFuture().join();
    }

    private void unlock(RLock lock, long owner) {
        try {
            lock.unlockAsync(owner).toCompletableFuture().join();
        } catch (RuntimeException e) {
            Throwable cause = e instanceof CompletionException ? e.getCause() : e;
            if (!(cause instanceof IllegalMonitorStateException)) {
                log.error("Agent锁释放失败，key: {}, owner: {}", lock.getName(), owner, e);
            }
        }
    }
}
