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

package com.nageoffer.ai.ragent.knowledge.schedule;

import com.baomidou.mybatisplus.core.toolkit.Wrappers;
import com.nageoffer.ai.ragent.knowledge.config.KnowledgeScheduleProperties;
import com.nageoffer.ai.ragent.knowledge.dao.entity.KnowledgeDocumentScheduleDO;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeDocumentScheduleMapper;
import com.nageoffer.ai.ragent.knowledge.enums.ScheduleRunStatus;
import com.nageoffer.ai.ragent.knowledge.task.KnowledgeDocumentChunkHandler;
import com.nageoffer.ai.ragent.knowledge.task.KnowledgeTaskStore;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionOperations;

import java.util.Date;

/**
 * 找出到点要刷新的文档，登记成后台任务，由 {@link DocumentRefresher} 处理
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class KnowledgeDocumentScheduleJob {

    private static final String SYSTEM_USER = "system";

    private final KnowledgeDocumentScheduleMapper scheduleMapper;
    private final KnowledgeScheduleProperties scheduleProperties;
    private final KnowledgeTaskStore taskStore;
    private final TransactionOperations transactionOperations;

    @Scheduled(fixedDelayString = "${rag.knowledge.schedule.scan-delay-ms:10000}")
    public void scan() {
        Date now = new Date();
        scheduleMapper.selectList(Wrappers.lambdaQuery(KnowledgeDocumentScheduleDO.class)
                .eq(KnowledgeDocumentScheduleDO::getEnabled, 1)
                .le(KnowledgeDocumentScheduleDO::getNextRunTime, now)
                .orderByAsc(KnowledgeDocumentScheduleDO::getNextRunTime)
                .last("LIMIT " + Math.max(scheduleProperties.getBatchSize(), 1))
        ).forEach(schedule -> register(schedule, now));
    }

    /**
     * 登记任务和改下次时间在同一个事务里。几个实例同时扫到时，只有一个能改成时间，其他的连同登记一起撤销。
     * 先登记再改时间：别处也是先锁任务、再锁定时记录，顺序反了会死锁
     */
    private void register(KnowledgeDocumentScheduleDO schedule, Date now) {
        String docId = schedule.getDocId();
        Date next = nextRunTime(schedule, now);
        transactionOperations.executeWithoutResult(tx -> {
            boolean queued = next != null && taskStore.enqueue(KnowledgeDocumentChunkHandler.TYPE, docId,
                    KnowledgeDocumentChunkHandler.REFRESH, SYSTEM_USER);
            var update = Wrappers.lambdaUpdate(KnowledgeDocumentScheduleDO.class)
                    .set(KnowledgeDocumentScheduleDO::getNextRunTime, next)
                    .eq(KnowledgeDocumentScheduleDO::getId, schedule.getId())
                    .eq(KnowledgeDocumentScheduleDO::getEnabled, 1)
                    .le(KnowledgeDocumentScheduleDO::getNextRunTime, now);
            if (next == null) {
                update.set(KnowledgeDocumentScheduleDO::getEnabled, 0)
                        .set(KnowledgeDocumentScheduleDO::getLastStatus, ScheduleRunStatus.FAILED.getCode())
                        .set(KnowledgeDocumentScheduleDO::getLastError, "定时表达式算不出下次时间，已关闭定时");
            } else if (!queued) {
                update.set(KnowledgeDocumentScheduleDO::getLastStatus, ScheduleRunStatus.SKIPPED.getCode())
                        .set(KnowledgeDocumentScheduleDO::getLastError, "到点时文档正在处理，跳过这次");
            }
            if (scheduleMapper.update(update) == 0) {
                tx.setRollbackOnly();
            }
        });
    }

    private static Date nextRunTime(KnowledgeDocumentScheduleDO schedule, Date now) {
        try {
            return CronScheduleHelper.nextRunTime(schedule.getCronExpr(), now);
        } catch (IllegalArgumentException e) {
            log.warn("定时表达式不合法, docId={}, cron={}", schedule.getDocId(), schedule.getCronExpr());
            return null;
        }
    }
}
