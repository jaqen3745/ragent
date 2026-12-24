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
import com.nageoffer.ai.ragent.framework.context.UserContext;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.framework.exception.ServiceException;
import com.nageoffer.ai.ragent.knowledge.config.KnowledgeTaskProperties;
import com.nageoffer.ai.ragent.knowledge.dao.entity.KnowledgeBaseDO;
import com.nageoffer.ai.ragent.knowledge.dao.entity.KnowledgeDocumentDO;
import com.nageoffer.ai.ragent.knowledge.dao.entity.KnowledgeDocumentScheduleDO;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeBaseMapper;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeDocumentMapper;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeDocumentScheduleMapper;
import com.nageoffer.ai.ragent.knowledge.enums.DocumentStatus;
import com.nageoffer.ai.ragent.knowledge.enums.ScheduleRunStatus;
import com.nageoffer.ai.ragent.knowledge.handler.RemoteFileFetcher;
import com.nageoffer.ai.ragent.knowledge.handler.RemoteFileFetcher.RemoteFetchResult;
import com.nageoffer.ai.ragent.knowledge.service.KnowledgeDocumentService;
import com.nageoffer.ai.ragent.knowledge.task.KnowledgeTask;
import com.nageoffer.ai.ragent.knowledge.task.KnowledgeTaskStore;
import com.nageoffer.ai.ragent.rag.dto.StoredFileDTO;
import com.nageoffer.ai.ragent.rag.service.FileStorageService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionOperations;

import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.time.Duration;
import java.util.Date;
import java.util.List;

/**
 * 定时刷新一篇文档：重新抓取，内容变了就换成新文件重新分块。由后台任务调用，失败后的重试和崩溃后的恢复都归任务表管
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class DocumentRefresher {

    private static final int MAX_ERROR_CHARS = 500;

    private final KnowledgeDocumentMapper documentMapper;
    private final KnowledgeDocumentScheduleMapper scheduleMapper;
    private final KnowledgeBaseMapper knowledgeBaseMapper;
    private final KnowledgeDocumentService documentService;
    private final RemoteFileFetcher remoteFileFetcher;
    private final FileStorageService fileStorageService;
    private final KnowledgeTaskStore taskStore;
    private final KnowledgeTaskProperties taskProperties;
    private final TransactionOperations transactionOperations;

    /**
     * 可以重复执行，每次都从抓取开始。失败时抛异常
     */
    public void refresh(KnowledgeTask task) {
        String docId = task.bizId();
        KnowledgeDocumentDO doc = documentMapper.selectById(docId);
        KnowledgeDocumentScheduleDO schedule = scheduleMapper.selectOne(
                Wrappers.lambdaQuery(KnowledgeDocumentScheduleDO.class).eq(KnowledgeDocumentScheduleDO::getDocId, docId));
        // 上次做到一半没做完。这时旧分块可能已经换掉了，所以不管内容变没变都要重做
        boolean redo = doc != null && DocumentStatus.RUNNING.getCode().equals(doc.getStatus());
        if (doc == null || schedule == null || !redo && !Integer.valueOf(1).equals(schedule.getEnabled())) {
            log.info("排队期间文档被删、被停用或关掉了定时，不再刷新, docId={}", docId);
            return;
        }

        Date startTime = new Date();
        try (RemoteFetchResult fetched = remoteFileFetcher.fetchIfChanged(doc.getSourceLocation(),
                redo ? null : schedule.getLastEtag(), redo ? null : schedule.getLastModified(),
                redo ? null : schedule.getLastContentHash(), doc.getDocName())) {
            if (!fetched.changed()) {
                recordResult(docId, startTime, ScheduleRunStatus.SKIPPED, fetched);
                return;
            }
            StoredFileDTO newFile = store(doc, fetched);
            try {
                if (markRunning(task)) {
                    documentService.executeRefresh(docId, newFile,
                            () -> recordResult(docId, startTime, ScheduleRunStatus.SUCCESS, fetched));
                } else {
                    log.info("抓取途中文档被删、被停用或任务被别人接手，这次的结果不要了, docId={}", docId);
                }
            } finally {
                deleteUnused(docId, List.of(doc.getFileUrl(), newFile.getUrl()));
            }
        }
    }

    /**
     * 不再重试了，记下原因，等下个周期
     */
    public void recordFailure(String docId, String error) {
        scheduleMapper.update(Wrappers.lambdaUpdate(KnowledgeDocumentScheduleDO.class)
                .set(KnowledgeDocumentScheduleDO::getLastRunTime, new Date())
                .set(KnowledgeDocumentScheduleDO::getLastStatus, ScheduleRunStatus.FAILED.getCode())
                .set(KnowledgeDocumentScheduleDO::getLastError,
                        error != null && error.length() > MAX_ERROR_CHARS ? error.substring(0, MAX_ERROR_CHARS) : error)
                .eq(KnowledgeDocumentScheduleDO::getDocId, docId));
    }

    private void recordResult(String docId, Date startTime, ScheduleRunStatus status, RemoteFetchResult fetched) {
        scheduleMapper.update(Wrappers.lambdaUpdate(KnowledgeDocumentScheduleDO.class)
                .set(KnowledgeDocumentScheduleDO::getLastRunTime, startTime)
                .set(status == ScheduleRunStatus.SUCCESS, KnowledgeDocumentScheduleDO::getLastSuccessTime, new Date())
                .set(KnowledgeDocumentScheduleDO::getLastStatus, status.getCode())
                .set(KnowledgeDocumentScheduleDO::getLastError, fetched.message())
                .set(KnowledgeDocumentScheduleDO::getLastEtag, fetched.etag())
                .set(KnowledgeDocumentScheduleDO::getLastModified, fetched.lastModified())
                .set(KnowledgeDocumentScheduleDO::getLastContentHash, fetched.contentHash())
                .eq(KnowledgeDocumentScheduleDO::getDocId, docId));
    }

    private StoredFileDTO store(KnowledgeDocumentDO doc, RemoteFetchResult fetched) {
        KnowledgeBaseDO kb = knowledgeBaseMapper.selectById(doc.getKbId());
        if (kb == null) {
            throw new ClientException("知识库不存在");
        }
        try (InputStream content = Files.newInputStream(fetched.tempFile())) {
            return fileStorageService.upload(kb.getCollectionName(), content, fetched.size(), fetched.fileName(), fetched.contentType());
        } catch (IOException e) {
            throw new ServiceException("保存抓取的文件失败: " + e.getMessage());
        }
    }

    /**
     * 确认任务还在自己手里，才把文档标成处理中：处理中的文档必须有对应的任务，不然服务崩溃后没人接着做，会一直停在处理中
     */
    private boolean markRunning(KnowledgeTask task) {
        return Boolean.TRUE.equals(transactionOperations.execute(tx -> {
            int updated = documentMapper.update(Wrappers.lambdaUpdate(KnowledgeDocumentDO.class)
                    .set(KnowledgeDocumentDO::getStatus, DocumentStatus.RUNNING.getCode())
                    .set(KnowledgeDocumentDO::getUpdatedBy, UserContext.getUsername())
                    .set(KnowledgeDocumentDO::getUpdateTime, new Date())
                    .eq(KnowledgeDocumentDO::getId, task.bizId())
                    .eq(KnowledgeDocumentDO::getEnabled, 1));
            if (updated > 0 && taskStore.renew(task, Duration.ofSeconds(taskProperties.getLeaseSeconds()))) {
                return true;
            }
            tx.setRollbackOnly();
            return false;
        }));
    }

    /**
     * 新旧文件只留一个，以数据库里写的为准：事务提交了但没收到回执时，按成功失败来删会误删正在用的
     */
    private void deleteUnused(String docId, List<String> urls) {
        try {
            KnowledgeDocumentDO latest = documentMapper.selectById(docId);
            urls.stream().filter(url -> latest == null || !url.equals(latest.getFileUrl()))
                    .forEach(fileStorageService::deleteByUrl);
        } catch (Exception e) {
            log.warn("刷新后清理文件失败, docId={}, files={}", docId, urls, e);
        }
    }
}
