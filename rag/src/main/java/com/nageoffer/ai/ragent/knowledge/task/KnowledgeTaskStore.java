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

import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

/**
 * 后台任务表 t_knowledge_task 的读写
 * <p>
 * 一个业务对象一行：处理成功就删掉，放弃的留着备查。next_run_time 表示这一行什么时候可以被领取，
 * 领取后往后推一个租期，处理中不断续期；服务崩溃后没人续期，到点就能被别人领走。
 * 时间全部用数据库的，避免各实例时钟不一致
 */
@Repository
@RequiredArgsConstructor
@SuppressWarnings({"SqlDialectInspection", "SqlNoDataSourceInspection"})
public class KnowledgeTaskStore {

    private static final int MAX_ERROR_CHARS = 500;

    private final JdbcTemplate jdbcTemplate;

    /**
     * 登记一条任务。要和业务状态的修改放在同一个事务里
     *
     * @return 同一对象已有任务在等待或处理时返回 false
     */
    public boolean enqueue(String type, String bizId, String payload, String operator) {
        return jdbcTemplate.update("""
                INSERT INTO t_knowledge_task (type, biz_id, payload, operator) VALUES (?, ?, ?, ?)
                ON CONFLICT (type, biz_id) DO UPDATE
                SET payload = EXCLUDED.payload, operator = EXCLUDED.operator, status = 'pending', attempts = 0,
                    next_run_time = CURRENT_TIMESTAMP, lock_owner = NULL, last_error = NULL,
                    create_time = CURRENT_TIMESTAMP, update_time = CURRENT_TIMESTAMP
                WHERE t_knowledge_task.status = 'failed'
                """, type, bizId, payload, operator) > 0;
    }

    /**
     * 有没有参数相同、还没做完的任务。已经放弃的重新开始，否则永远做不完
     */
    public boolean resumeByPayload(String type, String payload) {
        jdbcTemplate.update("""
                UPDATE t_knowledge_task
                SET status = 'pending', attempts = 0, next_run_time = CURRENT_TIMESTAMP, update_time = CURRENT_TIMESTAMP
                WHERE type = ? AND payload = ? AND status = 'failed'
                """, type, payload);
        return Boolean.TRUE.equals(jdbcTemplate.queryForObject(
                "SELECT EXISTS (SELECT 1 FROM t_knowledge_task WHERE type = ? AND payload = ?)", Boolean.class, type, payload));
    }

    /**
     * 领取到点的任务。SKIP LOCKED 保证多个实例同时来领也不会领到同一条。
     * 定时刷新的排在最后，很多文档一起到点时，用户手动点的不用排在它们后面
     */
    public List<KnowledgeTask> claim(int limit, Duration lease) {
        String token = UUID.randomUUID().toString();
        return jdbcTemplate.query("""
                UPDATE t_knowledge_task t
                SET status = 'running', attempts = t.attempts + 1, lock_owner = ?,
                    next_run_time = CURRENT_TIMESTAMP + make_interval(secs => ?), update_time = CURRENT_TIMESTAMP
                FROM (SELECT type, biz_id FROM t_knowledge_task
                      WHERE status <> 'failed' AND next_run_time <= CURRENT_TIMESTAMP
                      ORDER BY (payload = ?) IS TRUE, next_run_time LIMIT ? FOR UPDATE SKIP LOCKED) due
                WHERE t.type = due.type AND t.biz_id = due.biz_id
                RETURNING t.type, t.biz_id, t.payload, t.operator, t.attempts
                """, (rs, row) -> new KnowledgeTask(rs.getString(1), rs.getString(2), rs.getString(3),
                rs.getString(4), rs.getInt(5), token), token, lease.toSeconds(),
                KnowledgeDocumentChunkHandler.REFRESH, limit);
    }

    /**
     * 续期。返回 false 说明任务已被别人接手
     */
    public boolean renew(KnowledgeTask task, Duration lease) {
        return jdbcTemplate.update("""
                UPDATE t_knowledge_task SET next_run_time = CURRENT_TIMESTAMP + make_interval(secs => ?)
                WHERE type = ? AND biz_id = ? AND lock_owner = ?
                """, lease.toSeconds(), task.type(), task.bizId(), task.token()) > 0;
    }

    public boolean complete(KnowledgeTask task) {
        return jdbcTemplate.update("DELETE FROM t_knowledge_task WHERE type = ? AND biz_id = ? AND lock_owner = ?",
                task.type(), task.bizId(), task.token()) > 0;
    }

    public boolean retryLater(KnowledgeTask task, Duration delay, String error) {
        return release(task, "pending", delay, error);
    }

    public boolean giveUp(KnowledgeTask task, String error) {
        return release(task, "failed", Duration.ZERO, error);
    }

    /**
     * 业务对象没了，任务记录一起删
     */
    public void remove(String type, String bizId) {
        jdbcTemplate.update("DELETE FROM t_knowledge_task WHERE type = ? AND biz_id = ?", type, bizId);
    }

    private boolean release(KnowledgeTask task, String status, Duration delay, String error) {
        String message = error != null && error.length() > MAX_ERROR_CHARS ? error.substring(0, MAX_ERROR_CHARS) : error;
        return jdbcTemplate.update("""
                UPDATE t_knowledge_task
                SET status = ?, next_run_time = CURRENT_TIMESTAMP + make_interval(secs => ?), lock_owner = NULL,
                    last_error = ?, update_time = CURRENT_TIMESTAMP
                WHERE type = ? AND biz_id = ? AND lock_owner = ?
                """, status, delay.toSeconds(), message, task.type(), task.bizId(), task.token()) > 0;
    }
}
