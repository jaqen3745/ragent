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

import cn.hutool.core.thread.ThreadFactoryBuilder;
import com.nageoffer.ai.ragent.framework.context.LoginUser;
import com.nageoffer.ai.ragent.framework.context.UserContext;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.knowledge.config.KnowledgeTaskProperties;
import lombok.extern.slf4j.Slf4j;
import org.springframework.context.SmartLifecycle;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionOperations;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.function.Function;
import java.util.stream.Collectors;

/**
 * 从任务表取任务来执行
 * <p>
 * 有几个空位就领几条，处理不过来的留在表里，别的实例可以领走
 */
@Slf4j
@Component
public class KnowledgeTaskWorker implements SmartLifecycle {

    /**
     * 停机时等在途任务多久。没等到的不用管，租期过后会被重新领取
     */
    private static final long STOP_WAIT_SECONDS = 20;

    private final KnowledgeTaskStore store;
    private final Map<String, KnowledgeTaskHandler> handlers;
    private final KnowledgeTaskProperties properties;
    private final TransactionOperations transactionOperations;
    private final Duration lease;
    private final Set<KnowledgeTask> running = ConcurrentHashMap.newKeySet();

    private ScheduledExecutorService timer;
    private ExecutorService executor;
    private volatile boolean started;

    public KnowledgeTaskWorker(KnowledgeTaskStore store, List<KnowledgeTaskHandler> handlers,
                               KnowledgeTaskProperties properties, TransactionOperations transactionOperations) {
        this.store = store;
        this.handlers = handlers.stream().collect(Collectors.toMap(KnowledgeTaskHandler::type, Function.identity()));
        this.properties = properties;
        this.transactionOperations = transactionOperations;
        this.lease = Duration.ofSeconds(properties.getLeaseSeconds());
    }

    @Override
    public void start() {
        // 取任务和续期各占一个线程，互不耽误
        timer = Executors.newScheduledThreadPool(2, threads("kb_task_timer_"));
        executor = Executors.newFixedThreadPool(properties.getConcurrency(), threads("kb_task_"));
        timer.scheduleWithFixedDelay(this::poll, 0, properties.getPollMs(), TimeUnit.MILLISECONDS);
        long renewMs = lease.toMillis() / 4;
        timer.scheduleWithFixedDelay(this::renewAll, renewMs, renewMs, TimeUnit.MILLISECONDS);
        started = true;
    }

    @Override
    public void stop() {
        started = false;
        executor.shutdown();
        try {
            if (!executor.awaitTermination(STOP_WAIT_SECONDS, TimeUnit.SECONDS)) {
                log.warn("停机时还有 {} 条后台任务没做完，{} 秒后会被重新领取", running.size(), lease.toSeconds());
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        timer.shutdownNow();
    }

    @Override
    public boolean isRunning() {
        return started;
    }

    void poll() {
        int free = properties.getConcurrency() - running.size();
        if (!started || free <= 0) {
            return;
        }
        try {
            for (KnowledgeTask task : store.claim(free, lease)) {
                running.add(task);
                executor.execute(() -> run(task));
            }
        } catch (Exception e) {
            // 抛出去的话定时器就不再执行了
            log.error("领取后台任务失败，稍后再试", e);
        }
    }

    private void renewAll() {
        for (KnowledgeTask task : running) {
            try {
                if (!store.renew(task, lease) && running.contains(task)) {
                    log.warn("后台任务已被别的实例接手: {}", task);
                }
            } catch (Exception e) {
                log.warn("后台任务续期失败，稍后再试: {}", task, e);
            }
        }
    }

    void run(KnowledgeTask task) {
        UserContext.set(LoginUser.builder().username(task.operator()).build());
        try {
            execute(task);
        } catch (Exception e) {
            // 多半是数据库连不上，结果没记下来。租期过后会重新领取
            log.error("后台任务状态没有写回: {}", task, e);
        } finally {
            running.remove(task);
            UserContext.clear();
        }
    }

    private void execute(KnowledgeTask task) {
        KnowledgeTaskHandler handler = handlers.get(task.type());
        if (handler == null) {
            throw new IllegalStateException("没有对应的处理器");
        }
        // 崩溃不会走到下面的失败处理，次数要在这里拦，免得一篇会撑爆内存的文档让服务反复崩溃
        if (task.attempts() > handler.maxAttempts()) {
            giveUp(handler, task, "处理途中服务多次中断");
            return;
        }
        log.info("开始后台任务: {}", task);
        try {
            handler.handle(task);
        } catch (Throwable e) {
            boolean retry = !(e instanceof ClientException) && task.attempts() < handler.maxAttempts();
            log.error("后台任务失败，{}: {}", retry ? "稍后重试" : "不再重试", task, e);
            if (retry) {
                store.retryLater(task, handler.retryDelay(task.attempts()), message(e));
            } else {
                giveUp(handler, task, message(e));
            }
            return;
        }
        store.complete(task);
    }

    private void giveUp(KnowledgeTaskHandler handler, KnowledgeTask task, String error) {
        transactionOperations.executeWithoutResult(status -> {
            if (store.giveUp(task, error)) {
                handler.onGiveUp(task, error);
            }
        });
    }

    private static String message(Throwable e) {
        return e.getMessage() == null ? e.toString() : e.getMessage();
    }

    private static ThreadFactory threads(String prefix) {
        return ThreadFactoryBuilder.create().setNamePrefix(prefix).build();
    }
}
