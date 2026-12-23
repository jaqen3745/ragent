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

package com.nageoffer.ai.ragent.ingestion.service.impl;

import cn.hutool.core.bean.BeanUtil;
import cn.hutool.core.lang.Assert;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.mzt.logapi.starter.annotation.LogRecord;
import com.nageoffer.ai.ragent.audit.constant.BizChangeBizType;
import com.nageoffer.ai.ragent.audit.constant.BizChangeOperationType;
import com.nageoffer.ai.ragent.audit.support.BizChangeLogContext;
import com.nageoffer.ai.ragent.ingestion.controller.request.IngestionPipelineCreateRequest;
import com.nageoffer.ai.ragent.ingestion.controller.request.IngestionPipelineNodeRequest;
import com.nageoffer.ai.ragent.ingestion.controller.request.IngestionPipelineUpdateRequest;
import com.nageoffer.ai.ragent.ingestion.controller.vo.IngestionPipelineNodeVO;
import com.nageoffer.ai.ragent.ingestion.controller.vo.IngestionPipelineVO;
import com.nageoffer.ai.ragent.ingestion.dao.entity.IngestionPipelineDO;
import com.nageoffer.ai.ragent.ingestion.dao.entity.IngestionPipelineNodeDO;
import com.nageoffer.ai.ragent.ingestion.dao.mapper.IngestionPipelineMapper;
import com.nageoffer.ai.ragent.ingestion.dao.mapper.IngestionPipelineNodeMapper;
import com.nageoffer.ai.ragent.core.ingest.IngestServiceClient;
import com.nageoffer.ai.ragent.core.ingest.IngestionPlan;
import com.nageoffer.ai.ragent.framework.context.UserContext;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.ingestion.IngestionNodeType;
import com.nageoffer.ai.ragent.ingestion.service.IngestionPipelineService;
import com.nageoffer.ai.ragent.knowledge.support.IngestionSpecCodec;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionOperations;
import org.springframework.util.StringUtils;

import java.util.EnumMap;
import java.util.List;
import java.util.Map;

/**
 * 数据清洗流水线业务逻辑实现
 */
@Service
@RequiredArgsConstructor
public class IngestionPipelineServiceImpl implements IngestionPipelineService {

    private final IngestionPipelineMapper pipelineMapper;
    private final IngestionPipelineNodeMapper nodeMapper;
    private final ObjectMapper objectMapper;
    private final IngestServiceClient ingestServiceClient;
    private final IngestionSpecCodec ingestionSpecCodec;
    private final TransactionOperations transactionOperations;
    private final BizChangeLogContext bizChangeLogContext;

    @Override
    @LogRecord(
            success = "创建数据通道：{{#request.name}}",
            fail = "创建数据通道失败：{{#_errorMsg}}",
            type = BizChangeBizType.INGESTION_PIPELINE,
            subType = BizChangeOperationType.CREATE,
            bizNo = BizChangeLogContext.BIZ_ID_EXPRESSION,
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public IngestionPipelineVO create(IngestionPipelineCreateRequest request) {
        Assert.notNull(request, () -> new ClientException("请求不能为空"));
        IngestionPipelineDO pipeline = IngestionPipelineDO.builder()
                .name(request.getName())
                .description(request.getDescription())
                .createdBy(UserContext.getUsername())
                .updatedBy(UserContext.getUsername())
                .build();
        validate(request.getNodes());
        save(() -> {
            pipelineMapper.insert(pipeline);
            replaceNodes(pipeline.getId(), request.getNodes());
        });
        IngestionPipelineVO result = toVO(pipeline, fetchNodes(pipeline.getId()));
        bizChangeLogContext.put(String.valueOf(pipeline.getId()), null, result);
        return result;
    }

    @Override
    @LogRecord(
            success = "更新数据通道：{{#pipelineId}}",
            fail = "更新数据通道失败：{{#_errorMsg}}",
            type = BizChangeBizType.INGESTION_PIPELINE,
            subType = BizChangeOperationType.UPDATE,
            bizNo = "{{#pipelineId}}",
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public IngestionPipelineVO update(String pipelineId, IngestionPipelineUpdateRequest request) {
        IngestionPipelineDO pipeline = pipelineMapper.selectById(pipelineId);
        Assert.notNull(pipeline, () -> new ClientException("未找到数据通道"));
        IngestionPipelineVO before = toVO(BeanUtil.copyProperties(pipeline, IngestionPipelineDO.class), fetchNodes(pipeline.getId()));

        if (StringUtils.hasText(request.getName())) {
            pipeline.setName(request.getName());
        }
        if (request.getDescription() != null) {
            pipeline.setDescription(request.getDescription());
        }
        pipeline.setUpdatedBy(UserContext.getUsername());
        validate(request.getNodes());
        save(() -> {
            pipelineMapper.updateById(pipeline);
            replaceNodes(pipelineId, request.getNodes());
        });
        IngestionPipelineVO result = toVO(pipelineMapper.selectById(pipelineId), fetchNodes(pipeline.getId()));
        bizChangeLogContext.put(pipelineId, before, result);
        return result;
    }

    @Override
    public IngestionPipelineVO get(String pipelineId) {
        IngestionPipelineDO pipeline = pipelineMapper.selectById(pipelineId);
        Assert.notNull(pipeline, () -> new ClientException("未找到数据通道"));
        return toVO(pipeline, fetchNodes(pipeline.getId()));
    }

    @Override
    public IPage<IngestionPipelineVO> page(Page<IngestionPipelineVO> page, String keyword) {
        Page<IngestionPipelineDO> mpPage = new Page<>(page.getCurrent(), page.getSize());
        LambdaQueryWrapper<IngestionPipelineDO> qw = new LambdaQueryWrapper<IngestionPipelineDO>()
                .eq(IngestionPipelineDO::getDeleted, 0)
                .like(StringUtils.hasText(keyword), IngestionPipelineDO::getName, keyword)
                .orderByDesc(IngestionPipelineDO::getUpdateTime);
        IPage<IngestionPipelineDO> result = pipelineMapper.selectPage(mpPage, qw);
        Page<IngestionPipelineVO> voPage = new Page<>(result.getCurrent(), result.getSize(), result.getTotal());
        voPage.setRecords(result.getRecords().stream()
                .map(each -> toVO(each, fetchNodes(each.getId())))
                .toList());
        return voPage;
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    @LogRecord(
            success = "删除数据通道：{{#pipelineId}}",
            fail = "删除数据通道失败：{{#_errorMsg}}",
            type = BizChangeBizType.INGESTION_PIPELINE,
            subType = BizChangeOperationType.DELETE,
            bizNo = "{{#pipelineId}}",
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void delete(String pipelineId) {
        IngestionPipelineDO pipeline = pipelineMapper.selectById(pipelineId);
        Assert.notNull(pipeline, () -> new ClientException("未找到数据通道"));
        IngestionPipelineVO before = toVO(BeanUtil.copyProperties(pipeline, IngestionPipelineDO.class), fetchNodes(pipeline.getId()));
        pipeline.setDeleted(1);
        pipeline.setUpdatedBy(UserContext.getUsername());
        pipelineMapper.deleteById(pipeline);

        LambdaQueryWrapper<IngestionPipelineNodeDO> qw = new LambdaQueryWrapper<IngestionPipelineNodeDO>()
                .eq(IngestionPipelineNodeDO::getPipelineId, pipeline.getId());
        nodeMapper.delete(qw);
        bizChangeLogContext.put(pipelineId, before, null);
    }

    @Override
    public IngestionPlan plan(String pipelineId) {
        if (pipelineMapper.selectById(pipelineId) == null) {
            throw new ClientException("文档选的数据通道已被删除，请重新选择");
        }
        return toPlan(fetchNodes(pipelineId).stream()
                .map(node -> new Step(IngestionNodeType.fromValue(node.getNodeType()),
                        parseJson(node.getSettingsJson()), parseJson(node.getConditionJson()))).toList());
    }

    /**
     * 一个步骤的配置，来自请求或者数据库
     */
    private record Step(IngestionNodeType type, JsonNode settings, JsonNode condition) {
    }

    private IngestionPlan toPlan(List<Step> steps) {
        Map<IngestionNodeType, Step> byType = new EnumMap<>(IngestionNodeType.class);
        for (Step step : steps) {
            if (byType.put(step.type(), step) != null) {
                throw new ClientException("数据通道里“" + step.type().getLabel() + "”配了两次，请重新编辑");
            }
        }
        JsonNode parser = settingsOf(byType.get(IngestionNodeType.PARSER));
        // 分块参数和“直接分块”是同一套，默认值和校验也用同一份
        ObjectNode chunker = settingsOf(byType.get(IngestionNodeType.CHUNKER)).put("parseProfile", parser.path("parseProfile").asText());
        ObjectNode processing = objectMapper.createObjectNode();
        if (parser.has("allowedTypes")) {
            processing.set("allowedTypes", parser.get("allowedTypes"));
        }
        for (IngestionNodeType type : List.of(IngestionNodeType.ENHANCER, IngestionNodeType.ENRICHER)) {
            Step step = byType.get(type);
            if (step != null) {
                ObjectNode settings = settingsOf(step);
                settings.set("condition", step.condition());
                processing.set(type.getValue(), settings);
            }
        }
        return new IngestionPlan(ingestionSpecCodec.read(ingestionSpecCodec.normalize(chunker.toString())), processing);
    }

    private ObjectNode settingsOf(Step step) {
        return step != null && step.settings() instanceof ObjectNode settings ? settings.deepCopy() : objectMapper.createObjectNode();
    }

    /**
     * 步骤怎么配才算对，由入库服务判断，这里不另写一份规则
     */
    private void validate(List<IngestionPipelineNodeRequest> nodes) {
        if (nodes != null) {
            ingestServiceClient.validate(toPlan(nodes.stream()
                    .map(node -> new Step(IngestionNodeType.fromValue(node.getNodeType()),
                            objectMapper.valueToTree(node.getSettings()), objectMapper.valueToTree(node.getCondition())))
                    .toList()).processing());
        }
    }

    private void save(Runnable write) {
        try {
            transactionOperations.executeWithoutResult(status -> write.run());
        } catch (DuplicateKeyException e) {
            throw new ClientException("数据通道名称已存在");
        }
    }

    private void replaceNodes(String pipelineId, List<IngestionPipelineNodeRequest> nodes) {
        if (nodes == null) {
            return;
        }
        nodeMapper.physicalDeleteByPipelineId(pipelineId);
        for (IngestionPipelineNodeRequest node : nodes) {
            String type = IngestionNodeType.fromValue(node.getNodeType()).getValue();
            nodeMapper.insert(IngestionPipelineNodeDO.builder()
                    .pipelineId(pipelineId)
                    .nodeId(type)
                    .nodeType(type)
                    .settingsJson(toJson(node.getSettings()))
                    .conditionJson(toJson(node.getCondition()))
                    .createdBy(UserContext.getUsername())
                    .updatedBy(UserContext.getUsername())
                    .build());
        }
    }

    private List<IngestionPipelineNodeDO> fetchNodes(String pipelineId) {
        LambdaQueryWrapper<IngestionPipelineNodeDO> qw = new LambdaQueryWrapper<IngestionPipelineNodeDO>()
                .eq(IngestionPipelineNodeDO::getPipelineId, pipelineId)
                .eq(IngestionPipelineNodeDO::getDeleted, 0);
        return nodeMapper.selectList(qw);
    }

    private IngestionPipelineVO toVO(IngestionPipelineDO pipeline, List<IngestionPipelineNodeDO> nodes) {
        IngestionPipelineVO vo = BeanUtil.toBean(pipeline, IngestionPipelineVO.class);
        vo.setNodes(nodes.stream().map(this::toNodeVO).toList());
        return vo;
    }

    private IngestionPipelineNodeVO toNodeVO(IngestionPipelineNodeDO node) {
        IngestionPipelineNodeVO vo = new IngestionPipelineNodeVO();
        vo.setNodeType(node.getNodeType());
        JsonNode settings = parseJson(node.getSettingsJson());
        if (settings instanceof ObjectNode) {
            vo.setSettings(objectMapper.convertValue(settings, new TypeReference<>() {
            }));
        }
        vo.setCondition(objectMapper.convertValue(parseJson(node.getConditionJson()), Object.class));
        return vo;
    }

    private String toJson(Object value) {
        JsonNode node = objectMapper.valueToTree(value);
        return node == null || node.isNull() ? null : node.toString();
    }

    private JsonNode parseJson(String raw) {
        if (!StringUtils.hasText(raw)) {
            return null;
        }
        try {
            return objectMapper.readTree(raw);
        } catch (Exception e) {
            return null;
        }
    }
}
