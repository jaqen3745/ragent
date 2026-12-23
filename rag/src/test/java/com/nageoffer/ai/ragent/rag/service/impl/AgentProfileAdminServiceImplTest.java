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

package com.nageoffer.ai.ragent.rag.service.impl;

import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.nageoffer.ai.ragent.audit.support.BizChangeLogContext;
import com.nageoffer.ai.ragent.rag.controller.vo.AgentPromptConfigVO;
import com.nageoffer.ai.ragent.rag.core.prompt.AgentPromptSlot;
import com.nageoffer.ai.ragent.rag.dao.entity.AgentProfileDO;
import com.nageoffer.ai.ragent.rag.dao.entity.AgentPromptDO;
import com.nageoffer.ai.ragent.rag.dao.mapper.AgentProfileMapper;
import com.nageoffer.ai.ragent.rag.dao.mapper.AgentPromptMapper;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.apache.ibatis.session.Configuration;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.util.Arrays;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class AgentProfileAdminServiceImplTest {

    private final AgentProfileMapper profileMapper = mock(AgentProfileMapper.class);
    private final AgentPromptMapper promptMapper = mock(AgentPromptMapper.class);
    private final AgentProfileAdminServiceImpl service = new AgentProfileAdminServiceImpl(profileMapper,
            promptMapper, mock(BizChangeLogContext.class));

    @BeforeAll
    static void initLambdaCache() {
        TableInfoHelper.initTableInfo(new MapperBuilderAssistant(new Configuration(), ""), AgentProfileDO.class);
        TableInfoHelper.initTableInfo(new MapperBuilderAssistant(new Configuration(), ""), AgentPromptDO.class);
    }

    /**
     * 激活只写 active 一列：读出的整行若原样写回，会把并发刚保存的名称、描述改回旧值
     */
    @Test
    void activateWritesOnlyActiveFlag() {
        when(profileMapper.selectById("agent-b")).thenReturn(AgentProfileDO.builder()
                .id("agent-b").name("读出时的旧名称").description("读出时的旧描述").builtin(0).active(0).build());

        service.activate("agent-b");

        ArgumentCaptor<AgentProfileDO> written = ArgumentCaptor.forClass(AgentProfileDO.class);
        verify(profileMapper).updateById(written.capture());
        assertThat(written.getValue()).usingRecursiveComparison()
                .isEqualTo(AgentProfileDO.builder().id("agent-b").active(1).build());
    }

    /**
     * 库里可能还有 Workflow 时期的槽位，既不列出来，也不计入覆盖率
     */
    @Test
    void ignoresSlotsLeftOverFromWorkflow() {
        when(profileMapper.selectById("agent-b")).thenReturn(AgentProfileDO.builder().id("agent-b").builtin(0).build());
        when(profileMapper.selectList(any())).thenReturn(List.of(AgentProfileDO.builder().id("agent-b").builtin(0).build()));
        when(promptMapper.selectList(any())).thenReturn(List.of(
                AgentPromptDO.builder().agentId("agent-b").slotKey("KB_ANSWER").content("旧的合成要求").build(),
                AgentPromptDO.builder().agentId("agent-b").slotKey("AGENT_MAIN").content("你是客服").build()));

        AgentPromptConfigVO config = service.loadPrompts("agent-b");

        assertThat(config.getSlots()).extracting(AgentPromptConfigVO.Slot::getSlotKey)
                .containsExactly(Arrays.stream(AgentPromptSlot.values()).map(Enum::name).toArray(String[]::new));
        assertThat(config.getSlots().get(0).getContent()).isEqualTo("你是客服");
        assertThat(service.list().getAgents().get(0).getEffectiveSlots()).isEqualTo(1);
    }
}
