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

import com.nageoffer.ai.ragent.framework.context.UserContext;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.knowledge.config.KnowledgeTaskProperties;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.transaction.support.TransactionOperations;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.atLeast;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.timeout;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class KnowledgeTaskWorkerTest {

    private final KnowledgeTaskStore store = mock(KnowledgeTaskStore.class);
    private final KnowledgeTaskHandler handler = mock(KnowledgeTaskHandler.class);
    private final KnowledgeTaskProperties properties = new KnowledgeTaskProperties();
    private KnowledgeTaskWorker worker;

    @BeforeEach
    void setUp() {
        when(handler.type()).thenReturn("demo");
        when(handler.maxAttempts()).thenReturn(3);
        when(handler.retryDelay(anyInt())).thenReturn(Duration.ofSeconds(10));
        when(store.giveUp(any(), any())).thenReturn(true);
        worker = new KnowledgeTaskWorker(store, List.of(handler), properties, TransactionOperations.withoutTransaction());
    }

    @Test
    void shouldCompleteAndRunAsOperator() {
        AtomicReference<String> user = new AtomicReference<>();
        doAnswer(call -> {
            user.set(UserContext.getUsername());
            return null;
        }).when(handler).handle(any());

        KnowledgeTask task = task("demo", 1);
        worker.run(task);

        verify(store).complete(task);
        assertEquals("alice", user.get());
        assertNull(UserContext.getUsername());
    }

    @Test
    void shouldRetryUntilAttemptsRunOut() {
        doThrow(new IllegalStateException("上游超时")).when(handler).handle(any());

        KnowledgeTask second = task("demo", 2);
        worker.run(second);
        verify(store).retryLater(second, Duration.ofSeconds(10), "上游超时");
        verify(handler, never()).onGiveUp(any(), any());

        KnowledgeTask last = task("demo", 3);
        worker.run(last);
        verify(store).giveUp(last, "上游超时");
        verify(handler).onGiveUp(last, "上游超时");
        verify(store, never()).complete(any());
    }

    @Test
    void shouldNotRetryClientException() {
        doThrow(new ClientException("文件内容为空")).when(handler).handle(any());

        KnowledgeTask task = task("demo", 1);
        worker.run(task);

        verify(store).giveUp(task, "文件内容为空");
        verify(handler).onGiveUp(task, "文件内容为空");
    }

    @Test
    void shouldGiveUpWithoutRunningAfterRepeatedCrashes() {
        KnowledgeTask task = task("demo", 4);
        worker.run(task);

        verify(handler, never()).handle(any());
        verify(handler).onGiveUp(task, "处理途中服务多次中断");
    }

    @Test
    void shouldLeaveBusinessAloneWhenTaskWasTakenOver() {
        when(store.giveUp(any(), any())).thenReturn(false);
        doThrow(new ClientException("x")).when(handler).handle(any());

        worker.run(task("demo", 1));

        verify(handler, never()).onGiveUp(any(), any());
    }

    @Test
    void shouldKeepTaskForLaterWhenResultCannotBeSaved() {
        doThrow(new IllegalStateException("数据库断开")).when(store).complete(any());

        worker.run(task("demo", 1));
        worker.run(task("unknown", 1));

        verify(store, never()).giveUp(any(), any());
    }

    @Test
    void shouldClaimOnlyFreeSlotsAndRenewWhileRunning() throws Exception {
        properties.setConcurrency(2);
        properties.setPollMs(100);
        properties.setLeaseSeconds(1);
        worker = new KnowledgeTaskWorker(store, List.of(handler), properties, TransactionOperations.withoutTransaction());
        CountDownLatch finish = new CountDownLatch(1);
        doAnswer(call -> finish.await(5, TimeUnit.SECONDS)).when(handler).handle(any());
        KnowledgeTask task = task("demo", 1);
        when(store.claim(anyInt(), any())).thenThrow(new IllegalStateException("数据库断开"))
                .thenReturn(List.of(task)).thenReturn(List.of());

        worker.start();
        try {
            // 第一次领取出错也要继续；占着一个位子时只再领一条
            verify(store, timeout(3000).atLeastOnce()).claim(eq(1), any());
            verify(store, timeout(3000).atLeast(2)).renew(eq(task), any());
            finish.countDown();
            verify(store, timeout(3000)).complete(task);
        } finally {
            finish.countDown();
            worker.stop();
        }
        verify(store, atLeast(2)).claim(eq(2), any());
        assertTrue(!worker.isRunning());
    }

    private static KnowledgeTask task(String type, int attempts) {
        return new KnowledgeTask(type, "1", null, "alice", attempts, "token-" + attempts);
    }
}
