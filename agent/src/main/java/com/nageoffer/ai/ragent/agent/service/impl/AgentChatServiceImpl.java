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

package com.nageoffer.ai.ragent.agent.service.impl;

import cn.dev33.satoken.stp.StpUtil;
import cn.hutool.core.thread.ThreadFactoryBuilder;
import cn.hutool.core.util.IdUtil;
import cn.hutool.core.util.StrUtil;
import com.nageoffer.ai.ragent.agent.config.ConditionalOnAgentEngine;
import com.nageoffer.ai.ragent.agent.service.AgentChatService;
import com.nageoffer.ai.ragent.agent.service.handler.AgentRunGate;
import com.nageoffer.ai.ragent.agent.service.handler.AgentServiceClient;
import com.nageoffer.ai.ragent.agent.service.handler.AgentServiceClient.Event;
import com.nageoffer.ai.ragent.agent.service.handler.AgentServiceClient.EventStream;
import com.nageoffer.ai.ragent.framework.context.UserContext;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.framework.web.SseEmitterSender;
import jakarta.annotation.PreDestroy;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import java.io.IOException;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executor;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Agent 流式对话：加锁 → 交给 Python 服务跑 → 转发事件 → 释放锁
 * 审核、提示词、工具、记忆、消息落库都在 Python 侧
 */
@Slf4j
@Service
@ConditionalOnAgentEngine
@RequiredArgsConstructor
public class AgentChatServiceImpl implements AgentChatService {

    /**
     * 结束事件。Python 发出它们时上下文和消息都已存好
     */
    private static final Set<String> TERMINAL_EVENTS = Set.of("finish", "cancel", "confirm");

    /**
     * 前端断开后，等 Python 收尾的上限
     */
    private static final long ABANDON_LIMIT_SECONDS = 30;

    /**
     * 两边连接意外断开时多久后放锁。Python 发现断开后要约 2 秒停下来并存好上下文
     */
    private static final long BROKEN_UNLOCK_SECONDS = 5;

    private final AgentRunGate runGate;
    private final AgentServiceClient agentService;

    private final ExecutorService relayExecutor = Executors.newCachedThreadPool(
            ThreadFactoryBuilder.create().setNamePrefix("agent_relay_").setDaemon(true).build());

    @Override
    public void streamChat(String question, String conversationId, SseEmitter emitter) {
        boolean created = StrUtil.isBlank(conversationId);
        String actualConversationId = created ? IdUtil.getSnowflakeNextIdStr() : conversationId;
        String taskId = IdUtil.getSnowflakeNextIdStr();
        run(actualConversationId, taskId, "/agent/v1/chat",
                new AskCommand(taskId, actualConversationId, created, question), emitter);
    }

    @Override
    public void confirmPendingTool(String conversationId, String messageId, boolean approved, SseEmitter emitter) {
        if (StrUtil.isBlank(conversationId) || StrUtil.isBlank(messageId)) {
            throw new ClientException("确认参数不完整");
        }
        String taskId = IdUtil.getSnowflakeNextIdStr();
        run(conversationId, taskId, "/agent/v1/chat/confirm",
                new ConfirmCommand(taskId, conversationId, messageId, approved), emitter);
    }

    @Override
    public void stopTask(String taskId) {
        agentService.stop(taskId, StpUtil.getTokenValue());
    }

    @PreDestroy
    public void shutdown() {
        relayExecutor.shutdown();
    }

    private void run(String conversationId, String taskId, String path, Object command, SseEmitter emitter) {
        String token = StpUtil.getTokenValue();
        Runnable releaseGate = runGate.acquire(UserContext.getUserId(), taskId, conversationId);
        try {
            EventStream upstream = agentService.open(path, command, token);
            AtomicBoolean settled = new AtomicBoolean(false);
            SseEmitterSender sender = new SseEmitterSender(emitter);
            stopWhenAbandoned(emitter, upstream, settled, taskId, token);
            relayExecutor.execute(() -> relay(upstream, sender, settled, taskId, releaseGate));
        } catch (RuntimeException | Error e) {
            // 没跑起来就没人替它放锁，看门狗会一直续期
            releaseGate.run();
            throw e;
        }
    }

    private void relay(EventStream upstream, SseEmitterSender sender, AtomicBoolean settled, String taskId, Runnable releaseGate) {
        Executor unlockExecutor = Runnable::run;
        try (upstream) {
            Event event;
            while ((event = upstream.next()) != null) {
                // 前端收到结束事件就可能立刻发下一句，锁要先放开
                if (TERMINAL_EVENTS.contains(event.name()) && settled.compareAndSet(false, true)) {
                    releaseGate.run();
                }
                // 前端已断开时这里什么都不发，继续读是为了等 Python 存完再放锁
                sender.sendEvent(event.name(), event.data());
            }
        } catch (IOException e) {
            log.error("Agent 事件流中断, taskId: {}", taskId, e);
            unlockExecutor = CompletableFuture.delayedExecutor(BROKEN_UNLOCK_SECONDS, TimeUnit.SECONDS);
        } finally {
            if (settled.compareAndSet(false, true)) {
                unlockExecutor.execute(releaseGate);
            }
            // 没有 done 事件，前端会按断线处理
            sender.complete();
        }
    }

    /**
     * 用户关页面、断网或超时，通知 Python 停下来，否则它会空跑到迭代上限
     */
    private void stopWhenAbandoned(SseEmitter emitter, EventStream upstream, AtomicBoolean settled, String taskId, String token) {
        AtomicBoolean stopping = new AtomicBoolean(false);
        Runnable stop = () -> {
            if (settled.get() || !stopping.compareAndSet(false, true)) {
                return;
            }
            // 到时还没读完就断开，免得锁一直被占着
            CompletableFuture.delayedExecutor(ABANDON_LIMIT_SECONDS, TimeUnit.SECONDS).execute(upstream::cancel);
            // 不占用容器的回调线程
            CompletableFuture.runAsync(() -> agentService.stop(taskId, token), relayExecutor).exceptionally(e -> {
                log.error("通知 Agent 停止失败，直接断开, taskId: {}", taskId, e);
                upstream.cancel();
                return null;
            });
        };
        emitter.onTimeout(stop);
        emitter.onError(e -> stop.run());
        // 用户关闭页面走 completeWithError，容器不触发 onTimeout/onError，只有 onCompletion 能兜住
        emitter.onCompletion(stop);
    }

    record AskCommand(String taskId, String conversationId, boolean created, String question) {
    }

    record ConfirmCommand(String taskId, String conversationId, String messageId, boolean approved) {
    }
}
