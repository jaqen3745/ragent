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

package com.nageoffer.ai.ragent.knowledge.service.impl;

import cn.hutool.core.bean.BeanUtil;
import cn.hutool.core.bean.copier.CopyOptions;
import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.io.FileUtil;
import cn.hutool.core.lang.Assert;
import cn.hutool.core.util.StrUtil;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.core.toolkit.Wrappers;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.mzt.logapi.starter.annotation.LogRecord;
import com.nageoffer.ai.ragent.audit.constant.BizChangeBizType;
import com.nageoffer.ai.ragent.audit.constant.BizChangeOperationType;
import com.nageoffer.ai.ragent.audit.support.BizChangeLogContext;
import com.nageoffer.ai.ragent.core.ingest.EmbeddedChunk;
import com.nageoffer.ai.ragent.core.ingest.DocumentIngestor;
import com.nageoffer.ai.ragent.core.ingest.DocumentRef;
import com.nageoffer.ai.ragent.core.ingest.IngestionOutcome;
import com.nageoffer.ai.ragent.core.ingest.IngestionPlan;
import com.nageoffer.ai.ragent.core.ingest.IngestionStep;
import com.nageoffer.ai.ragent.core.ingest.SupportedFileTypes;
import com.nageoffer.ai.ragent.core.ingest.VectorTarget;
import com.nageoffer.ai.ragent.core.ingest.ChunkIndexWriter;
import com.nageoffer.ai.ragent.framework.context.UserContext;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.framework.exception.ServiceException;
import com.nageoffer.ai.ragent.ingestion.dao.entity.IngestionPipelineDO;
import com.nageoffer.ai.ragent.ingestion.dao.mapper.IngestionPipelineMapper;
import com.nageoffer.ai.ragent.ingestion.service.IngestionPipelineService;
import com.nageoffer.ai.ragent.knowledge.config.KnowledgeScheduleProperties;
import com.nageoffer.ai.ragent.knowledge.controller.request.KnowledgeDocumentPageRequest;
import com.nageoffer.ai.ragent.knowledge.controller.request.KnowledgeDocumentUpdateRequest;
import com.nageoffer.ai.ragent.knowledge.controller.request.KnowledgeDocumentUploadRequest;
import com.nageoffer.ai.ragent.knowledge.controller.vo.KnowledgeDocumentChunkLogVO;
import com.nageoffer.ai.ragent.knowledge.controller.vo.KnowledgeDocumentSearchVO;
import com.nageoffer.ai.ragent.knowledge.controller.vo.KnowledgeDocumentVO;
import com.nageoffer.ai.ragent.knowledge.dao.entity.KnowledgeBaseDO;
import com.nageoffer.ai.ragent.knowledge.dao.entity.KnowledgeChunkDO;
import com.nageoffer.ai.ragent.knowledge.dao.entity.KnowledgeDocumentChunkLogDO;
import com.nageoffer.ai.ragent.knowledge.dao.entity.KnowledgeDocumentDO;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeBaseMapper;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeChunkMapper;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeDocumentChunkLogMapper;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeDocumentMapper;
import com.nageoffer.ai.ragent.knowledge.enums.DocumentStatus;
import com.nageoffer.ai.ragent.knowledge.enums.ProcessMode;
import com.nageoffer.ai.ragent.knowledge.enums.SourceType;
import com.nageoffer.ai.ragent.knowledge.handler.RemoteFileFetcher;
import com.nageoffer.ai.ragent.knowledge.schedule.CronScheduleHelper;
import com.nageoffer.ai.ragent.knowledge.service.KnowledgeChunkService;
import com.nageoffer.ai.ragent.knowledge.service.KnowledgeDocumentScheduleService;
import com.nageoffer.ai.ragent.knowledge.service.KnowledgeDocumentService;
import com.nageoffer.ai.ragent.knowledge.support.IngestionSpecCodec;
import com.nageoffer.ai.ragent.knowledge.support.VectorTargetResolver;
import com.nageoffer.ai.ragent.knowledge.task.KnowledgeDocumentChunkHandler;
import com.nageoffer.ai.ragent.knowledge.task.KnowledgeTaskStore;
import com.nageoffer.ai.ragent.rag.core.vector.VectorStoreService;
import com.nageoffer.ai.ragent.rag.dto.StoredFileDTO;
import com.nageoffer.ai.ragent.rag.service.FileStorageService;
import com.nageoffer.ai.ragent.rag.util.DisplayType;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionOperations;
import org.springframework.util.StringUtils;
import org.springframework.web.multipart.MultipartFile;

import java.io.InputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

@Slf4j
@Service
@RequiredArgsConstructor
public class KnowledgeDocumentServiceImpl implements KnowledgeDocumentService {

    private final KnowledgeBaseMapper knowledgeBaseMapper;
    private final KnowledgeDocumentMapper documentMapper;
    private final DocumentIngestor documentIngestor;
    private final ChunkIndexWriter chunkIndexWriter;
    private final IngestionSpecCodec ingestionSpecCodec;
    private final FileStorageService fileStorageService;
    private final VectorStoreService vectorStoreService;
    private final KnowledgeChunkService knowledgeChunkService;
    private final ObjectMapper objectMapper;
    private final KnowledgeDocumentScheduleService scheduleService;
    private final IngestionPipelineService ingestionPipelineService;
    private final IngestionPipelineMapper ingestionPipelineMapper;
    private final KnowledgeDocumentChunkLogMapper chunkLogMapper;
    private final KnowledgeChunkMapper chunkMapper;
    private final TransactionOperations transactionOperations;
    private final KnowledgeTaskStore taskStore;
    private final KnowledgeScheduleProperties scheduleProperties;
    private final RemoteFileFetcher remoteFileFetcher;
    private final VectorTargetResolver vectorTargetResolver;
    private final BizChangeLogContext bizChangeLogContext;

    @Override
    @LogRecord(
            success = "上传文档：{{#bizChangeName}}",
            fail = "上传文档失败：{{#_errorMsg}}",
            type = BizChangeBizType.KNOWLEDGE_DOCUMENT,
            subType = BizChangeOperationType.CREATE,
            bizNo = "{{#bizChangeBizId != null ? #bizChangeBizId : #kbId}}",
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public KnowledgeDocumentVO upload(String kbId, KnowledgeDocumentUploadRequest requestParam, MultipartFile file) {
        KnowledgeBaseDO kbDO = knowledgeBaseMapper.selectById(kbId);
        Assert.notNull(kbDO, () -> new ClientException("知识库不存在"));

        SourceType sourceType = SourceType.normalize(requestParam.getSourceType());
        validateSourceAndSchedule(sourceType, requestParam);
        // 摄取配置的校验排在存文件之前：它只看请求参数，而一旦落了对象再抛异常，
        // 存储里就留下一个没有文档指向它的孤儿。纯校验一律前置到第一个副作用之前
        ProcessModeConfig modeConfig = resolveProcessModeConfig(requestParam);
        StoredFileDTO stored = storeSupportedFile(kbDO.getCollectionName(), sourceType, requestParam.getSourceLocation(), file);

        KnowledgeDocumentDO documentDO = KnowledgeDocumentDO.builder()
                .kbId(kbId)
                .docName(stored.getOriginalFilename())
                .enabled(1)
                .chunkCount(0)
                .fileUrl(stored.getUrl())
                .fileType(stored.getDetectedType())
                .mimeType(stored.getMimeType())
                .fileSize(stored.getSize())
                .status(DocumentStatus.PENDING.getCode())
                .sourceType(sourceType.getValue())
                .sourceLocation(SourceType.URL == sourceType ? StrUtil.trimToNull(requestParam.getSourceLocation()) : null)
                .scheduleEnabled(isScheduleEnabled(sourceType, requestParam) ? 1 : 0)
                .scheduleCron(isScheduleEnabled(sourceType, requestParam) ? StrUtil.trimToNull(requestParam.getScheduleCron()) : null)
                .processMode(modeConfig.processMode().getValue())
                .ingestionSpec(modeConfig.ingestionSpec())
                .pipelineId(modeConfig.pipelineId())
                .createdBy(UserContext.getUsername())
                .updatedBy(UserContext.getUsername())
                .build();
        documentMapper.insert(documentDO);
        bizChangeLogContext.put(String.valueOf(documentDO.getId()), null, documentDO);
        bizChangeLogContext.putName(documentDO.getDocName());

        return BeanUtil.toBean(documentDO, KnowledgeDocumentVO.class);
    }

    @Override
    @LogRecord(
            success = "开始文档分块：{{#bizChangeName}}",
            fail = "开始文档分块失败：{{#_errorMsg}}",
            type = BizChangeBizType.KNOWLEDGE_DOCUMENT,
            subType = BizChangeOperationType.RUN,
            bizNo = "{{#docId}}",
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void startChunk(String docId) {
        KnowledgeDocumentDO beforeDO = documentMapper.selectById(docId);
        Assert.notNull(beforeDO, () -> new ClientException("文档不存在"));

        //文档被禁用，无法执行分块操作，否则会检索到不允许的向量
        if (!Integer.valueOf(1).equals(beforeDO.getEnabled())) {
            throw new ClientException("文档未启用，暂不支持分块操作");
        }

        bizChangeLogContext.putName(beforeDO.getDocName());
        KnowledgeDocumentDO before = BeanUtil.copyProperties(beforeDO, KnowledgeDocumentDO.class);
        String operator = UserContext.getUsername();
        // 改状态和登记任务在同一个事务里，要么都成，要么都不成
        transactionOperations.executeWithoutResult(tx -> {
            // 用 Wrapper 更新不会自动填 updateTime
            int updated = documentMapper.update(
                    new LambdaUpdateWrapper<KnowledgeDocumentDO>()
                            .set(KnowledgeDocumentDO::getStatus, DocumentStatus.RUNNING.getCode())
                            .set(KnowledgeDocumentDO::getUpdatedBy, operator)
                            .set(KnowledgeDocumentDO::getUpdateTime, new Date())
                            .eq(KnowledgeDocumentDO::getId, docId)
                            .ne(KnowledgeDocumentDO::getStatus, DocumentStatus.RUNNING.getCode())
            );
            if (updated == 0 || !taskStore.enqueue(KnowledgeDocumentChunkHandler.TYPE, docId, null, operator)) {
                throw new ClientException("文档分块操作正在进行中，请稍后再试");
            }
            scheduleService.upsertSchedule(documentMapper.selectById(docId));
        });
        bizChangeLogContext.put(docId, before, documentMapper.selectById(docId));
    }

    @Override
    public void executeChunk(String docId) {
        KnowledgeDocumentDO documentDO = documentMapper.selectById(docId);
        // 上次已经做完、只是没来得及销掉任务，或者文档已经删了，都不用再做
        if (documentDO == null || !DocumentStatus.RUNNING.getCode().equals(documentDO.getStatus())) {
            log.warn("文档不在分块状态，跳过分块任务, docId={}", docId);
            return;
        }
        closeInterruptedLogs(docId);
        runChunkTask(documentDO, () -> {
        });
    }

    @Override
    public void executeRefresh(String docId, StoredFileDTO newFile, Runnable onSuccess) {
        KnowledgeDocumentDO documentDO = documentMapper.selectById(docId);
        documentDO.setFileUrl(newFile.getUrl());
        documentDO.setFileType(newFile.getDetectedType());
        documentDO.setFileSize(newFile.getSize());
        closeInterruptedLogs(docId);
        runChunkTask(documentDO, onSuccess);
    }

    /**
     * 上次处理到一半服务崩溃了，日志还停在处理中
     */
    private void closeInterruptedLogs(String docId) {
        chunkLogMapper.update(Wrappers.lambdaUpdate(KnowledgeDocumentChunkLogDO.class)
                .set(KnowledgeDocumentChunkLogDO::getStatus, DocumentStatus.FAILED.getCode())
                .set(KnowledgeDocumentChunkLogDO::getErrorMessage, "处理途中服务中断")
                .set(KnowledgeDocumentChunkLogDO::getEndTime, new Date())
                .eq(KnowledgeDocumentChunkLogDO::getDocId, docId)
                .eq(KnowledgeDocumentChunkLogDO::getStatus, DocumentStatus.RUNNING.getCode()));
    }

    /**
     * 分块并把文档标成成功。失败时只记日志，抛给调用方决定重试还是标成失败
     *
     * @param documentDO 文件信息用这里的，定时刷新时是还没写进库的新文件
     * @param onSuccess  和标成成功在同一个事务里执行
     */
    private void runChunkTask(KnowledgeDocumentDO documentDO, Runnable onSuccess) {
        String docId = documentDO.getId();
        ProcessMode processMode = ProcessMode.normalize(documentDO.getProcessMode());
        KnowledgeBaseDO kbDO = knowledgeBaseMapper.selectById(documentDO.getKbId());
        VectorTarget target = vectorTargetResolver.resolve(kbDO);
        DocumentRef doc = documentRef(documentDO);

        KnowledgeDocumentChunkLogDO chunkLog = KnowledgeDocumentChunkLogDO.builder()
                .docId(docId)
                .status(DocumentStatus.RUNNING.getCode())
                .processMode(processMode.getValue())
                .pipelineId(documentDO.getPipelineId())
                .startTime(new Date())
                .build();
        chunkLogMapper.insert(chunkLog);

        long startTime = System.currentTimeMillis();
        List<IngestionStep> steps = new ArrayList<>();
        try {
            IngestionPlan plan = ProcessMode.PIPELINE == processMode
                    ? ingestionPipelineService.plan(documentDO.getPipelineId())
                    : IngestionPlan.direct(ingestionSpecCodec.read(documentDO.getIngestionSpec()));
            chunkLogMapper.updateById(KnowledgeDocumentChunkLogDO.builder()
                    .id(chunkLog.getId()).parseProfile(plan.spec().parseProfile().getCode()).build());
            IngestionOutcome outcome = documentIngestor.run(doc, storedName(documentDO), readFileBytes(documentDO), plan, target, steps::add);
            transactionOperations.executeWithoutResult(tx -> {
                markChunkSucceeded(documentDO, outcome);
                finishChunkLog(chunkLog.getId(), DocumentStatus.SUCCESS, outcome.chunkCount(), steps, startTime, null);
                onSuccess.run();
            });
        } catch (Exception e) {
            finishChunkLog(chunkLog.getId(), DocumentStatus.FAILED, 0, steps, startTime, e.getMessage());
            throw e;
        }
    }

    private DocumentRef documentRef(KnowledgeDocumentDO documentDO) {
        return new DocumentRef(documentDO.getId(), documentDO.getKbId(), documentDO.getDocName());
    }

    /**
     * 存储路径留着上传时的扩展名；当时就没有扩展名的，用识别出来的类型
     */
    private static String storedName(KnowledgeDocumentDO documentDO) {
        String fileUrl = documentDO.getFileUrl();
        return FileUtil.extName(fileUrl).isEmpty() ? fileUrl + "." + documentDO.getFileType() : fileUrl;
    }

    private void markChunkSucceeded(KnowledgeDocumentDO documentDO, IngestionOutcome outcome) {
        KnowledgeDocumentDO update = KnowledgeDocumentDO.builder()
                .status(DocumentStatus.SUCCESS.getCode())
                .chunkCount(outcome.chunkCount())
                .fileUrl(documentDO.getFileUrl())
                .fileType(documentDO.getFileType())
                .fileSize(documentDO.getFileSize())
                // 按内容识别出的真实 MIME；展示用的 file_type 仍由扩展名决定，两者互不导出
                .mimeType(outcome.mimeType())
                .updatedBy(UserContext.getUsername())
                .build();
        if (documentMapper.update(update, whileChunking(documentDO.getId())) == 0) {
            throw new ServiceException("文档已不在分块状态，这次的结果作废");
        }
    }

    private static LambdaUpdateWrapper<KnowledgeDocumentDO> whileChunking(String docId) {
        return Wrappers.lambdaUpdate(KnowledgeDocumentDO.class)
                .eq(KnowledgeDocumentDO::getId, docId)
                .eq(KnowledgeDocumentDO::getStatus, DocumentStatus.RUNNING.getCode());
    }

    /**
     * 只查状态不够：从查到改之间，定时刷新可能刚好开始分块，所以要写进更新条件
     */
    private static LambdaUpdateWrapper<KnowledgeDocumentDO> unlessChunking(String docId) {
        return Wrappers.lambdaUpdate(KnowledgeDocumentDO.class)
                .eq(KnowledgeDocumentDO::getId, docId)
                .ne(KnowledgeDocumentDO::getStatus, DocumentStatus.RUNNING.getCode());
    }

    private byte[] readFileBytes(KnowledgeDocumentDO documentDO) {
        try (InputStream is = fileStorageService.openStream(documentDO.getFileUrl())) {
            return is.readAllBytes();
        } catch (Exception e) {
            throw new ServiceException("读取文件内容失败：docId=" + documentDO.getId());
        }
    }

    private void finishChunkLog(String logId, DocumentStatus status, int chunkCount, List<IngestionStep> steps,
                                long startTime, String errorMessage) {
        chunkLogMapper.updateById(KnowledgeDocumentChunkLogDO.builder()
                .id(logId)
                .status(status.getCode())
                .chunkCount(chunkCount)
                .totalDuration(System.currentTimeMillis() - startTime)
                .errorMessage(errorMessage)
                .steps(writeSteps(steps))
                .endTime(new Date())
                .build());
    }

    private String writeSteps(List<IngestionStep> steps) {
        try {
            return objectMapper.writeValueAsString(steps);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException(e);
        }
    }

    private List<IngestionStep> readSteps(String json) {
        try {
            return StringUtils.hasText(json) ? objectMapper.readValue(json, new TypeReference<>() {
            }) : List.of();
        } catch (JsonProcessingException e) {
            log.warn("分块日志里的步骤读不出来: {}", json, e);
            return List.of();
        }
    }

    private record ProcessModeConfig(ProcessMode processMode, String ingestionSpec, String pipelineId) {
    }

    @Override
    public void markChunkFailed(String docId) {
        transactionOperations.executeWithoutResult(status -> {
            documentMapper.update(KnowledgeDocumentDO.builder()
                    .status(DocumentStatus.FAILED.getCode())
                    .updatedBy(UserContext.getUsername())
                    .build(), whileChunking(docId));
            closeInterruptedLogs(docId);
        });
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    @LogRecord(
            success = "删除文档：{{#bizChangeName}}",
            fail = "删除文档失败：{{#_errorMsg}}",
            type = BizChangeBizType.KNOWLEDGE_DOCUMENT,
            subType = BizChangeOperationType.DELETE,
            bizNo = "{{#docId}}",
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void delete(String docId) {
        KnowledgeDocumentDO documentDO = documentMapper.selectById(docId);
        Assert.notNull(documentDO, () -> new ClientException("文档不存在"));
        bizChangeLogContext.putName(documentDO.getDocName());
        KnowledgeDocumentDO before = BeanUtil.copyProperties(documentDO, KnowledgeDocumentDO.class);

        if (documentMapper.update(KnowledgeDocumentDO.builder().updatedBy(UserContext.getUsername()).build(),
                unlessChunking(docId).set(KnowledgeDocumentDO::getDeleted, 1)) == 0) {
            throw new ClientException("文档正在分块中，无法删除");
        }
        taskStore.remove(KnowledgeDocumentChunkHandler.TYPE, docId);
        scheduleService.deleteByDocId(docId);
        chunkLogMapper.delete(Wrappers.lambdaQuery(KnowledgeDocumentChunkLogDO.class)
                .eq(KnowledgeDocumentChunkLogDO::getDocId, docId));

        // 一次调用覆盖全部落点：关系库块与向量都在扇出里，未来加索引后端也自动跟随
        KnowledgeBaseDO kbDO = knowledgeBaseMapper.selectById(documentDO.getKbId());
        chunkIndexWriter.deleteDocument(vectorTargetResolver.resolve(kbDO), documentRef(documentDO));
        deleteStoredFileQuietly(documentDO);
        deleteAssetsQuietly(docId);
        bizChangeLogContext.put(docId, before, null);
    }

    @Override
    public KnowledgeDocumentVO get(String docId) {
        KnowledgeDocumentDO documentDO = documentMapper.selectById(docId);
        Assert.notNull(documentDO, () -> new ClientException("文档不存在"));
        return BeanUtil.toBean(documentDO, KnowledgeDocumentVO.class);
    }

    @Override
    @LogRecord(
            success = "更新文档：{{#bizChangeName}}",
            fail = "更新文档失败：{{#_errorMsg}}",
            type = BizChangeBizType.KNOWLEDGE_DOCUMENT,
            subType = BizChangeOperationType.UPDATE,
            bizNo = "{{#docId}}",
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void update(String docId, KnowledgeDocumentUpdateRequest requestParam) {
        KnowledgeDocumentDO documentDO = documentMapper.selectById(docId);
        Assert.notNull(documentDO, () -> new ClientException("文档不存在"));
        bizChangeLogContext.putName(documentDO.getDocName());
        KnowledgeDocumentDO before = BeanUtil.copyProperties(documentDO, KnowledgeDocumentDO.class);

        // 禁止在文档分块运行时修改
        if (DocumentStatus.RUNNING.getCode().equals(documentDO.getStatus())) {
            throw new ClientException("文档正在分块中，无法修改");
        }

        String docName = requestParam == null ? null : requestParam.getDocName();
        if (!StringUtils.hasText(docName)) {
            throw new ClientException("文档名称不能为空");
        }

        LambdaUpdateWrapper<KnowledgeDocumentDO> updateWrapper = unlessChunking(docId)
                .set(KnowledgeDocumentDO::getDocName, docName.trim())
                .set(KnowledgeDocumentDO::getUpdatedBy, UserContext.getUsername());

        // 如果传了 processMode，校验并更新处理配置
        if (StringUtils.hasText(requestParam.getProcessMode())) {
            ProcessMode processMode = ProcessMode.normalize(requestParam.getProcessMode());
            updateWrapper.set(KnowledgeDocumentDO::getProcessMode, processMode.getValue());

            if (ProcessMode.CHUNK == processMode) {
                String spec = ingestionSpecCodec.normalize(requestParam.getIngestionSpec());
                updateWrapper.setSql("ingestion_spec = CAST({0} AS jsonb)", spec);
                updateWrapper.set(KnowledgeDocumentDO::getPipelineId, null);
            } else {
                if (!StringUtils.hasText(requestParam.getPipelineId())) {
                    throw new ClientException("使用Pipeline模式时，必须指定Pipeline ID");
                }
                try {
                    ingestionPipelineService.get(requestParam.getPipelineId());
                } catch (Exception e) {
                    throw new ClientException("指定的Pipeline不存在: " + requestParam.getPipelineId());
                }
                updateWrapper.set(KnowledgeDocumentDO::getPipelineId, requestParam.getPipelineId());
                updateWrapper.set(KnowledgeDocumentDO::getIngestionSpec, null);
            }
        }

        // 来源地址和定时只有网址导入的文档才有
        boolean remote = SourceType.URL.getValue().equalsIgnoreCase(documentDO.getSourceType());
        String newSourceLocation = remote ? StrUtil.trimToNull(requestParam.getSourceLocation()) : null;
        Integer newScheduleEnabled = remote ? requestParam.getScheduleEnabled() : null;
        String newScheduleCron = remote ? StrUtil.trimToNull(requestParam.getScheduleCron()) : null;

        if (newScheduleEnabled != null) {
            updateWrapper.set(KnowledgeDocumentDO::getScheduleEnabled, newScheduleEnabled);
        }
        if (newScheduleCron != null) {
            try {
                CronScheduleHelper.nextRunTime(newScheduleCron, new Date());
                // 验证 cron 周期不能太短（与 upsertSchedule 保持一致）
                if (CronScheduleHelper.isIntervalLessThan(newScheduleCron, new Date(), 60)) {
                    throw new ClientException("定时周期不能小于 60 秒");
                }
            } catch (IllegalArgumentException e) {
                throw new ClientException("定时表达式不合法: " + e.getMessage());
            }
            updateWrapper.set(KnowledgeDocumentDO::getScheduleCron, newScheduleCron);
        }
        Integer finalEnabled = newScheduleEnabled != null ? newScheduleEnabled : documentDO.getScheduleEnabled();
        if (remote && Integer.valueOf(1).equals(finalEnabled) && newScheduleCron == null
                && !StringUtils.hasText(documentDO.getScheduleCron())) {
            throw new ClientException("启用定时拉取时必须设置定时表达式");
        }

        // 其他内容都没问题了才抓取。抓取可能很慢，不能放在事务里占着数据库连接
        boolean moved = newSourceLocation != null && !newSourceLocation.equals(documentDO.getSourceLocation());
        StoredFileDTO newFile = null;
        if (moved) {
            KnowledgeBaseDO kbDO = knowledgeBaseMapper.selectById(documentDO.getKbId());
            newFile = storeSupportedFile(kbDO.getCollectionName(), SourceType.URL, newSourceLocation, null);
            updateWrapper.set(KnowledgeDocumentDO::getSourceLocation, newSourceLocation)
                    .set(KnowledgeDocumentDO::getFileUrl, newFile.getUrl())
                    .set(KnowledgeDocumentDO::getFileType, newFile.getDetectedType())
                    .set(KnowledgeDocumentDO::getMimeType, newFile.getMimeType())
                    .set(KnowledgeDocumentDO::getFileSize, newFile.getSize())
                    .set(KnowledgeDocumentDO::getStatus, DocumentStatus.PENDING.getCode())
                    // 抓取期间定时刷新或别人换过文件的话，那个文件会没人清理
                    .eq(KnowledgeDocumentDO::getFileUrl, documentDO.getFileUrl());
        }
        try {
            transactionOperations.executeWithoutResult(tx -> {
                if (documentMapper.update(updateWrapper) == 0) {
                    throw new ClientException(moved ? "文档正在分块或刚被改过，请稍后再试" : "文档正在分块中，无法修改");
                }
                if (moved) {
                    scheduleService.forgetFingerprint(docId);
                }
                if (newSourceLocation != null || newScheduleEnabled != null || newScheduleCron != null) {
                    scheduleService.upsertSchedule(documentMapper.selectById(docId));
                }
            });
        } finally {
            if (moved) {
                deleteUnusedFiles(docId, List.of(documentDO.getFileUrl(), newFile.getUrl()));
            }
        }
        bizChangeLogContext.put(docId, before, documentMapper.selectById(docId));
    }

    @Override
    public void deleteUnusedFiles(String docId, List<String> fileUrls) {
        try {
            KnowledgeDocumentDO latest = documentMapper.selectById(docId);
            fileUrls.stream().filter(url -> latest == null || !url.equals(latest.getFileUrl()))
                    .forEach(fileStorageService::deleteByUrl);
        } catch (Exception e) {
            log.warn("换文件后清理失败, docId={}, files={}", docId, fileUrls, e);
        }
    }

    @Override
    public IPage<KnowledgeDocumentVO> page(String kbId, KnowledgeDocumentPageRequest requestParam) {
        Page<KnowledgeDocumentDO> pageParam = new Page<>(requestParam.getCurrent(), requestParam.getSize());
        LambdaQueryWrapper<KnowledgeDocumentDO> queryWrapper = Wrappers.lambdaQuery(KnowledgeDocumentDO.class)
                .eq(KnowledgeDocumentDO::getKbId, kbId)
                .eq(KnowledgeDocumentDO::getDeleted, 0)
                .like(requestParam.getKeyword() != null && !requestParam.getKeyword().isBlank(), KnowledgeDocumentDO::getDocName, requestParam.getKeyword())
                .eq(requestParam.getStatus() != null && !requestParam.getStatus().isBlank(), KnowledgeDocumentDO::getStatus, requestParam.getStatus())
                .orderByDesc(KnowledgeDocumentDO::getCreateTime);

        IPage<KnowledgeDocumentVO> result = documentMapper.selectPage(pageParam, queryWrapper)
                .convert(each -> BeanUtil.toBean(each, KnowledgeDocumentVO.class));

        List<String> docIds = result.getRecords().stream()
                .map(KnowledgeDocumentVO::getId)
                .collect(Collectors.toList());
        Set<String> editedDocIds = findEditedDocIds(docIds);
        result.getRecords().forEach(vo -> vo.setChunksEdited(editedDocIds.contains(vo.getId())));

        return result;
    }

    private Set<String> findEditedDocIds(List<String> docIds) {
        if (docIds == null || docIds.isEmpty()) {
            return Collections.emptySet();
        }
        QueryWrapper<KnowledgeChunkDO> wrapper = new QueryWrapper<>();
        wrapper.select("DISTINCT doc_id")
                .in("doc_id", docIds)
                .apply("update_time > create_time + INTERVAL '1 second'");
        return chunkMapper.selectObjs(wrapper).stream()
                .map(String::valueOf)
                .collect(Collectors.toSet());
    }

    @Override
    public List<KnowledgeDocumentSearchVO> search(String keyword, int limit) {
        if (!StringUtils.hasText(keyword)) {
            return Collections.emptyList();
        }

        int size = Math.min(Math.max(limit, 1), 20);
        Page<KnowledgeDocumentDO> mpPage = new Page<>(1, size);
        LambdaQueryWrapper<KnowledgeDocumentDO> qw = new LambdaQueryWrapper<KnowledgeDocumentDO>()
                .eq(KnowledgeDocumentDO::getDeleted, 0)
                .like(KnowledgeDocumentDO::getDocName, keyword)
                .orderByDesc(KnowledgeDocumentDO::getUpdateTime);

        IPage<KnowledgeDocumentDO> result = documentMapper.selectPage(mpPage, qw);
        List<KnowledgeDocumentSearchVO> records = result.getRecords().stream()
                .map(each -> BeanUtil.toBean(each, KnowledgeDocumentSearchVO.class))
                .toList();
        if (records.isEmpty()) {
            return records;
        }

        Set<String> kbIds = new HashSet<>();
        for (KnowledgeDocumentSearchVO record : records) {
            if (record.getKbId() != null) {
                kbIds.add(record.getKbId());
            }
        }
        if (kbIds.isEmpty()) {
            return records;
        }

        List<KnowledgeBaseDO> bases = knowledgeBaseMapper.selectByIds(kbIds);
        Map<String, String> nameMap = new HashMap<>();
        if (bases != null) {
            for (KnowledgeBaseDO base : bases) {
                nameMap.put(base.getId(), base.getName());
            }
        }
        for (KnowledgeDocumentSearchVO record : records) {
            record.setKbName(nameMap.get(record.getKbId()));
        }
        return records;
    }

    @Override
    @LogRecord(
            success = "{{#enabled ? '启用' : '禁用'}}文档：{{#bizChangeName}}",
            fail = "修改文档启用状态失败：{{#_errorMsg}}",
            type = BizChangeBizType.KNOWLEDGE_DOCUMENT,
            subType = "{{#enabled ? 'ENABLE' : 'DISABLE'}}",
            bizNo = "{{#docId}}",
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void enable(String docId, boolean enabled) {
        KnowledgeDocumentDO documentDO = documentMapper.selectById(docId);
        Assert.notNull(documentDO, () -> new ClientException("文档不存在"));
        bizChangeLogContext.putName(documentDO.getDocName());
        KnowledgeDocumentDO before = BeanUtil.copyProperties(documentDO, KnowledgeDocumentDO.class);

        // 禁止在文档分块运行时修改
        if (DocumentStatus.RUNNING.getCode().equals(documentDO.getStatus())) {
            throw new ClientException("文档正在分块中，无法修改");
        }

        // 如果已经是目标状态，直接返回
        int targetEnabled = enabled ? 1 : 0;
        if (documentDO.getEnabled() != null && documentDO.getEnabled() == targetEnabled) {
            bizChangeLogContext.skip();
            return;
        }

        // 提前查知识库，两个分支都需要，避免重复查询
        KnowledgeBaseDO kbDO = knowledgeBaseMapper.selectById(documentDO.getKbId());
        String collectionName = kbDO.getCollectionName();

        // 启用时：embed 耗时较长，在事务外提前执行，避免长事务占用连接
        List<EmbeddedChunk> vectorChunks = Collections.emptyList();
        if (enabled) {
            // 向量文本取库里那份，不用展示文本重新组装——否则章节路径与表格 KV 渲染会静默丢失
            vectorChunks = knowledgeChunkService.embedPersistedChunks(docId, vectorTargetResolver.resolve(kbDO));
            if (CollUtil.isEmpty(vectorChunks)) {
                log.warn("启用文档时未找到任何 Chunk，仅更新启用状态并跳过向量重建，docId={}", docId);
            }
        }

        final List<EmbeddedChunk> finalEmbeddedChunks = vectorChunks;
        transactionOperations.executeWithoutResult(status -> {
            if (documentMapper.update(KnowledgeDocumentDO.builder()
                    .enabled(targetEnabled)
                    .updatedBy(UserContext.getUsername())
                    .build(), unlessChunking(docId)) == 0) {
                throw new ClientException("文档正在分块中，无法修改");
            }
            documentDO.setEnabled(targetEnabled);
            scheduleService.syncScheduleIfExists(documentDO);
            knowledgeChunkService.updateEnabledByDocId(docId, String.valueOf(kbDO.getId()), enabled);

            if (!enabled) {
                vectorStoreService.deleteDocumentVectors(collectionName, docId);
            } else if (CollUtil.isNotEmpty(finalEmbeddedChunks)) {
                vectorStoreService.indexDocumentChunks(collectionName, docId, finalEmbeddedChunks);
            }
        });
        bizChangeLogContext.put(docId, before, documentMapper.selectById(docId));
    }

    @Override
    public IPage<KnowledgeDocumentChunkLogVO> getChunkLogs(String docId, Page<KnowledgeDocumentChunkLogVO> page) {
        Page<KnowledgeDocumentChunkLogDO> mpPage = new Page<>(page.getCurrent(), page.getSize());
        LambdaQueryWrapper<KnowledgeDocumentChunkLogDO> qw = new LambdaQueryWrapper<KnowledgeDocumentChunkLogDO>()
                .eq(KnowledgeDocumentChunkLogDO::getDocId, docId)
                .orderByDesc(KnowledgeDocumentChunkLogDO::getCreateTime);

        IPage<KnowledgeDocumentChunkLogDO> result = chunkLogMapper.selectPage(mpPage, qw);

        List<KnowledgeDocumentChunkLogDO> records = result.getRecords();
        Map<String, String> pipelineNameMap = new HashMap<>();
        if (CollUtil.isNotEmpty(records)) {
            Set<String> pipelineIds = new HashSet<>();
            for (KnowledgeDocumentChunkLogDO record : records) {
                if (record.getPipelineId() != null) {
                    pipelineIds.add(record.getPipelineId());
                }
            }
            if (!pipelineIds.isEmpty()) {
                List<IngestionPipelineDO> pipelines = ingestionPipelineMapper.selectByIds(pipelineIds);
                if (CollUtil.isNotEmpty(pipelines)) {
                    for (IngestionPipelineDO pipeline : pipelines) {
                        pipelineNameMap.put(pipeline.getId(), pipeline.getName());
                    }
                }
            }
        }

        Page<KnowledgeDocumentChunkLogVO> voPage = new Page<>(result.getCurrent(), result.getSize(), result.getTotal());
        voPage.setRecords(records.stream().map(each -> {
            KnowledgeDocumentChunkLogVO vo = BeanUtil.toBean(each, KnowledgeDocumentChunkLogVO.class,
                    CopyOptions.create().setIgnoreProperties("steps"));
            vo.setSteps(readSteps(each.getSteps()));
            if (each.getPipelineId() != null) {
                vo.setPipelineName(pipelineNameMap.get(each.getPipelineId()));
            }
            Long totalDuration = each.getTotalDuration();
            if (totalDuration != null) {
                vo.setOtherDuration(getOther(vo.getSteps(), totalDuration));
            }
            return vo;
        }).toList());
        return voPage;
    }

    /**
     * 没有归到任何一步的时间，比如读文件、改状态
     */
    private static long getOther(List<IngestionStep> steps, long totalDuration) {
        long known = steps.stream().mapToLong(IngestionStep::durationMs).sum();
        return Math.max(0, totalDuration - known);
    }

    private boolean isScheduleEnabled(SourceType sourceType, KnowledgeDocumentUploadRequest request) {
        return SourceType.URL == sourceType && Boolean.TRUE.equals(request.getScheduleEnabled());
    }

    private void validateSourceAndSchedule(SourceType sourceType, KnowledgeDocumentUploadRequest request) {
        String sourceLocation = StrUtil.trimToNull(request.getSourceLocation());
        if (SourceType.URL == sourceType && !StringUtils.hasText(sourceLocation)) {
            throw new ClientException("来源地址不能为空");
        }
        if (!isScheduleEnabled(sourceType, request)) {
            return;
        }
        String scheduleCron = StrUtil.trimToNull(request.getScheduleCron());
        if (!StringUtils.hasText(scheduleCron)) {
            throw new ClientException("定时表达式不能为空");
        }
        try {
            if (CronScheduleHelper.isIntervalLessThan(scheduleCron, new java.util.Date(), scheduleProperties.getMinIntervalSeconds())) {
                throw new ClientException("定时周期不能小于 " + scheduleProperties.getMinIntervalSeconds() + " 秒");
            }
        } catch (IllegalArgumentException e) {
            throw new ClientException("定时表达式不合法");
        }
    }

    private ProcessModeConfig resolveProcessModeConfig(KnowledgeDocumentUploadRequest request) {
        ProcessMode processMode = ProcessMode.normalize(request.getProcessMode());
        if (ProcessMode.CHUNK == processMode) {
            return new ProcessModeConfig(processMode, ingestionSpecCodec.normalize(request.getIngestionSpec()), null);
        } else {
            if (!StringUtils.hasText(request.getPipelineId())) {
                throw new ClientException("使用Pipeline模式时，必须指定Pipeline ID");
            }
            try {
                ingestionPipelineService.get(request.getPipelineId());
            } catch (Exception e) {
                throw new ClientException("指定的Pipeline不存在: " + request.getPipelineId());
            }
            return new ProcessModeConfig(processMode, null, request.getPipelineId());
        }
    }

    /**
     * 存下文件。和分块时用的是同一套类型，解析不了的直接拒绝
     */
    private StoredFileDTO storeSupportedFile(String bucketName, SourceType sourceType, String sourceLocation, MultipartFile file) {
        StoredFileDTO stored = resolveStoredFile(bucketName, sourceType, sourceLocation, file);
        if (!SupportedFileTypes.contains(stored.getMimeType())) {
            fileStorageService.deleteByUrl(stored.getUrl());
            throw new ClientException("暂不支持的文件类型：" + stored.getDetectedType());
        }
        return stored;
    }

    private StoredFileDTO resolveStoredFile(String bucketName, SourceType sourceType, String sourceLocation, MultipartFile file) {
        if (SourceType.FILE == sourceType) {
            Assert.notNull(file, () -> new ClientException("上传文件不能为空"));
            return fileStorageService.upload(bucketName, file);
        }
        return remoteFileFetcher.fetchAndStore(bucketName, sourceLocation);
    }


    @Override
    public String preview(String docId) {
        KnowledgeDocumentDO documentDO = documentMapper.selectById(docId);
        Assert.notNull(documentDO, () -> new ClientException("文档不存在"));
        if (DisplayType.from(documentDO.getFileType()) != DisplayType.MARKDOWN) {
            throw new ClientException("仅支持预览 markdown 格式文档");
        }
        try (InputStream in = fileStorageService.openStream(documentDO.getFileUrl())) {
            return new String(in.readAllBytes(), java.nio.charset.StandardCharsets.UTF_8);
        } catch (ClientException e) {
            throw e;
        } catch (Exception e) {
            throw new ClientException("读取文档内容失败: " + e.getMessage());
        }
    }

    private void deleteStoredFileQuietly(KnowledgeDocumentDO documentDO) {
        if (documentDO == null || !StringUtils.hasText(documentDO.getFileUrl())) {
            return;
        }
        try {
            fileStorageService.deleteByUrl(documentDO.getFileUrl());
        } catch (Exception e) {
            log.warn("删除文档存储文件失败, docId={}, fileUrl={}", documentDO.getId(), documentDO.getFileUrl(), e);
        }
    }

    private void deleteAssetsQuietly(String docId) {
        try {
            fileStorageService.deleteAssets(docId, Set.of());
        } catch (Exception e) {
            log.warn("删除文档的图片失败, docId={}", docId, e);
        }
    }
}
