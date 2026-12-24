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

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;

import java.time.Duration;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.stream.Collectors;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 要真实的 PostgreSQL，连接信息读 SPRING_DATASOURCE_URL。在临时 schema 里建表，不碰已有数据
 */
@EnabledIfEnvironmentVariable(named = "RAGENT_TEST_DB", matches = "1")
class KnowledgeTaskStoreTest {

    private static final Duration LEASE = Duration.ofSeconds(60);

    private JdbcTemplate jdbc;
    private KnowledgeTaskStore store;

    @BeforeEach
    void setUp() {
        String url = System.getenv("SPRING_DATASOURCE_URL");
        new JdbcTemplate(new DriverManagerDataSource(url, "postgres", "postgres")).execute("""
                DROP SCHEMA IF EXISTS task_test CASCADE;
                CREATE SCHEMA task_test;
                CREATE TABLE task_test.t_knowledge_task (LIKE public.t_knowledge_task INCLUDING ALL);
                """);
        jdbc = new JdbcTemplate(new DriverManagerDataSource(url + "&currentSchema=task_test", "postgres", "postgres"));
        store = new KnowledgeTaskStore(jdbc);
    }

    @AfterEach
    void tearDown() {
        jdbc.execute("DROP SCHEMA task_test CASCADE");
    }

    @Test
    void shouldKeepOneActiveTaskPerObject() {
        assertTrue(store.enqueue("a", "1", "p", "alice"));
        assertFalse(store.enqueue("a", "1", "p", "bob"));
        assertTrue(store.enqueue("b", "1", null, "bob"));

        KnowledgeTask task = store.claim(1, LEASE).get(0);
        assertEquals("alice", task.operator());
        assertEquals("p", task.payload());
        assertFalse(store.enqueue("a", "1", "p", "bob"));

        assertTrue(store.giveUp(task, "坏".repeat(600)));
        assertTrue(store.enqueue("a", "1", "q", "bob"));
        KnowledgeTask again = store.claim(5, LEASE).stream().filter(t -> t.type().equals("a")).findFirst().orElseThrow();
        assertEquals("q", again.payload());
        assertEquals(1, again.attempts());
    }

    @Test
    void shouldHandTaskOverOnlyAfterLeaseExpires() {
        store.enqueue("a", "1", null, "alice");
        KnowledgeTask crashed = store.claim(5, LEASE).get(0);
        assertTrue(store.claim(5, LEASE).isEmpty());

        // 租期到了没人续
        assertTrue(store.renew(crashed, Duration.ofSeconds(-1)));
        KnowledgeTask taken = store.claim(5, LEASE).get(0);
        assertEquals(2, taken.attempts());

        // 原来那个实例又活过来，它说什么都不算数
        assertFalse(store.renew(crashed, LEASE));
        assertFalse(store.complete(crashed));
        assertFalse(store.retryLater(crashed, Duration.ZERO, "x"));
        assertFalse(store.giveUp(crashed, "x"));
        assertTrue(store.complete(taken));
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM t_knowledge_task", Integer.class));
    }

    @Test
    void shouldRestartGivenUpTasksWithTheSamePayload() {
        store.enqueue("a", "1", "p", "alice");
        assertFalse(store.resumeByPayload("a", "q"));
        assertFalse(store.resumeByPayload("b", "p"));
        KnowledgeTask task = store.claim(1, LEASE).get(0);
        assertTrue(store.resumeByPayload("a", "p"));
        // 正在处理的不受影响
        assertTrue(store.giveUp(task, "放弃"));
        assertTrue(store.claim(1, LEASE).isEmpty());
        assertTrue(store.resumeByPayload("a", "p"));
        assertEquals(1, store.claim(1, LEASE).get(0).attempts());
    }

    @Test
    void shouldWaitBeforeRetryAndNeverClaimFailed() {
        store.enqueue("a", "1", null, "alice");
        store.enqueue("a", "2", null, "alice");
        List<KnowledgeTask> tasks = store.claim(5, LEASE);
        assertTrue(store.retryLater(tasks.get(0), Duration.ofSeconds(30), "稍后"));
        assertTrue(store.giveUp(tasks.get(1), "放弃"));
        assertTrue(store.claim(5, LEASE).isEmpty());

        jdbc.update("UPDATE t_knowledge_task SET next_run_time = CURRENT_TIMESTAMP - interval '1 day'");
        List<KnowledgeTask> due = store.claim(5, LEASE);
        assertEquals(List.of(tasks.get(0).bizId()), due.stream().map(KnowledgeTask::bizId).toList());
        store.remove("a", "1");
        store.remove("a", "2");
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM t_knowledge_task", Integer.class));
    }

    @Test
    void shouldClaimRefreshesAfterEverythingElse() {
        store.enqueue("a", "1", KnowledgeDocumentChunkHandler.REFRESH, "system");
        store.enqueue("a", "2", null, "alice");
        store.enqueue("b", "3", "p", "alice");
        jdbc.update("UPDATE t_knowledge_task SET next_run_time = CURRENT_TIMESTAMP - interval '1 hour' WHERE biz_id = '1'");

        assertEquals(Set.of("2", "3"), store.claim(2, LEASE).stream().map(KnowledgeTask::bizId).collect(Collectors.toSet()));
        assertEquals("1", store.claim(2, LEASE).get(0).bizId());
    }

    @Test
    void shouldNeverHandSameTaskToTwoInstances() throws Exception {
        int total = 300;
        for (int i = 0; i < total; i++) {
            store.enqueue("a", String.valueOf(i), null, "alice");
        }
        ExecutorService instances = Executors.newFixedThreadPool(8);
        try {
            List<Future<List<String>>> results = new ArrayList<>();
            for (int i = 0; i < 8; i++) {
                results.add(instances.submit(() -> {
                    List<String> mine = new ArrayList<>();
                    // 有剩余就继续领：SKIP LOCKED 可能因为别人正占着而一条都没领到
                    while (jdbc.queryForObject("SELECT count(*) FROM t_knowledge_task WHERE status = 'pending'", Integer.class) > 0) {
                        store.claim(7, LEASE).forEach(task -> mine.add(task.bizId()));
                    }
                    return mine;
                }));
            }
            List<String> all = new ArrayList<>();
            for (Future<List<String>> result : results) {
                all.addAll(result.get());
            }
            Set<String> unique = new HashSet<>(all);
            assertEquals(total, all.size());
            assertEquals(total, unique.size());
        } finally {
            instances.shutdownNow();
        }
    }
}
