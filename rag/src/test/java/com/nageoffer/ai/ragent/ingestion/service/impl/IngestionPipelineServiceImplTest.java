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

import com.nageoffer.ai.ragent.audit.support.BizChangeLogContext;
import com.nageoffer.ai.ragent.core.ingest.IngestServiceClient;
import com.nageoffer.ai.ragent.core.ingest.IngestionPlan;
import com.nageoffer.ai.ragent.core.ingest.ParseProfile;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.ingestion.controller.request.IngestionPipelineNodeRequest;
import com.nageoffer.ai.ragent.ingestion.controller.request.IngestionPipelineUpdateRequest;
import com.nageoffer.ai.ragent.ingestion.dao.entity.IngestionPipelineDO;
import com.nageoffer.ai.ragent.ingestion.dao.entity.IngestionPipelineNodeDO;
import com.nageoffer.ai.ragent.ingestion.dao.mapper.IngestionPipelineMapper;
import com.nageoffer.ai.ragent.ingestion.dao.mapper.IngestionPipelineNodeMapper;
import com.nageoffer.ai.ragent.knowledge.support.IngestionSpecCodec;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.transaction.support.TransactionOperations;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.json.JsonMapper;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class IngestionPipelineServiceImplTest {

    private static final String ID = "pipeline-1";

    @Mock
    private IngestionPipelineMapper pipelineMapper;

    @Mock
    private IngestionPipelineNodeMapper nodeMapper;

    @Mock
    private IngestServiceClient ingestServiceClient;

    @Mock
    private BizChangeLogContext bizChangeLogContext;

    private final ObjectMapper mapper = new JsonMapper();
    private IngestionPipelineServiceImpl service;

    @BeforeEach
    void setUp() {
        service = new IngestionPipelineServiceImpl(pipelineMapper, nodeMapper, mapper, ingestServiceClient,
                new IngestionSpecCodec(mapper), TransactionOperations.withoutTransaction(), bizChangeLogContext);
        lenient().when(pipelineMapper.selectById(ID)).thenReturn(IngestionPipelineDO.builder().id(ID).name("默认").build());
    }

    @Test
    void updateReplacesTheOldNodes() throws Exception {
        when(nodeMapper.selectList(any())).thenReturn(List.of());
        service.update(ID, update("parser", "{\"allowedTypes\":[\"PDF\"]}"));

        InOrder order = inOrder(ingestServiceClient, nodeMapper);
        order.verify(ingestServiceClient).validate(argThat(value -> "PDF".equals(value.path("allowedTypes").path(0).asString())));
        // 逻辑删除会和重新插入的同名节点撞唯一键，所以是物理删除
        order.verify(nodeMapper).physicalDeleteByPipelineId(ID);
        order.verify(nodeMapper).insert(argThat((IngestionPipelineNodeDO node) ->
                ID.equals(node.getPipelineId()) && "parser".equals(node.getNodeType())));
    }

    @Test
    void nothingIsSavedWhenTheConfigurationIsRejected() throws Exception {
        when(nodeMapper.selectList(any())).thenReturn(List.of());
        doThrow(new ClientException("分块加工至少要选一项")).when(ingestServiceClient).validate(any());
        IngestionPipelineUpdateRequest request = update("enricher", "{\"tasks\":[]}");
        assertThrows(ClientException.class, () -> service.update(ID, request));
        // 分块参数不对的，在 Java 这边就拦下
        IngestionPipelineUpdateRequest badBudget = update("chunker", "{\"maxChars\":100,\"overlapChars\":100}");
        assertThrows(ClientException.class, () -> service.update(ID, badBudget));
        verify(nodeMapper, never()).physicalDeleteByPipelineId(any());
    }

    @Test
    void planCombinesTheSteps() {
        nodes(node("enricher", "{\"modelId\":\"qwen\",\"tasks\":[{\"type\":\"summary\"}]}", "{\"all\":[]}"),
                node("chunker", "{\"maxChars\":600}", null),
                node("parser", "{\"allowedTypes\":[\"PDF\"],\"parseProfile\":\"fidelity\"}", null));
        IngestionPlan plan = service.plan(ID);
        assertEquals(ParseProfile.FIDELITY, plan.spec().parseProfile());
        assertEquals(600, plan.spec().budget().maxChars());
        assertEquals(75, plan.spec().budget().overlapChars());
        assertEquals("{\"allowedTypes\":[\"PDF\"],\"enricher\":{\"modelId\":\"qwen\",\"tasks\":[{\"type\":\"summary\"}],"
                + "\"condition\":{\"all\":[]}}}", plan.processing().toString());
    }

    @Test
    void anEmptyPipelineUsesTheDefaults() {
        nodes();
        IngestionPlan plan = service.plan(ID);
        assertEquals(1024, plan.spec().budget().maxChars());
        assertTrue(plan.processing().isEmpty());
        nodes(node("chunker", "{\"maxChars\":-1}", null));
        assertTrue(service.plan(ID).spec().budget().isWholeDocument());
        assertFalse(service.plan(ID).processing().has("enhancer"));
    }

    @Test
    void explainsWhatIsWrongWithAPipeline() {
        assertThrows(ClientException.class, () -> service.plan("deleted"));
        nodes(node("chunker", null, null), node("chunker", null, null));
        assertEquals("数据通道里“分块”配了两次，请重新编辑",
                assertThrows(ClientException.class, () -> service.plan(ID)).getMessage());
        nodes(node("fetcher", null, null));
        assertThrows(ClientException.class, () -> service.plan(ID));
    }

    private void nodes(IngestionPipelineNodeDO... nodes) {
        when(nodeMapper.selectList(any())).thenReturn(List.of(nodes));
    }

    private static IngestionPipelineNodeDO node(String type, String settings, String condition) {
        return IngestionPipelineNodeDO.builder().nodeType(type).settingsJson(settings).conditionJson(condition).build();
    }

    private IngestionPipelineUpdateRequest update(String type, String settings) throws Exception {
        IngestionPipelineNodeRequest node = new IngestionPipelineNodeRequest();
        node.setNodeType(type);
        node.setSettings(mapper.readValue(settings, new TypeReference<>() {
        }));
        IngestionPipelineUpdateRequest request = new IngestionPipelineUpdateRequest();
        request.setNodes(List.of(node));
        return request;
    }
}
