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

package com.nageoffer.ai.ragent.agent.service.impl;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.nageoffer.ai.ragent.agent.dao.entity.AgentConversationDO;
import com.nageoffer.ai.ragent.agent.dao.entity.AgentMessageDO;
import com.nageoffer.ai.ragent.agent.dao.mapper.AgentConversationMapper;
import com.nageoffer.ai.ragent.agent.dao.mapper.AgentMessageMapper;
import com.nageoffer.ai.ragent.agent.dao.mapper.AgentStateMapper;
import com.nageoffer.ai.ragent.agent.service.handler.AgentRunGate;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.AbstractPlatformTransactionManager;
import org.springframework.transaction.support.DefaultTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class AgentConversationServiceImplTest {

    private static final String USER_ID = "u-1001";
    private static final String CONVERSATION_ID = "c-2002";

    static {
        // 脱离 SqlSession 时 lambda 列名缓存是空的，条件构造器取不出 SQL 片段
        TableInfoHelper.initTableInfo(
                new MapperBuilderAssistant(new MybatisConfiguration(), ""), AgentMessageDO.class);
        TableInfoHelper.initTableInfo(
                new MapperBuilderAssistant(new MybatisConfiguration(), ""), AgentConversationDO.class);
    }

    private AgentConversationMapper conversationMapper;
    private AgentMessageMapper messageMapper;
    private AgentStateMapper stateMapper;
    private AgentRunGate runGate;
    private Runnable releaseLock;
    private AgentConversationServiceImpl service;

    @BeforeEach
    void setUp() {
        conversationMapper = mock(AgentConversationMapper.class);
        messageMapper = mock(AgentMessageMapper.class);
        stateMapper = mock(AgentStateMapper.class);
        runGate = mock(AgentRunGate.class);
        releaseLock = mock(Runnable.class);
        when(runGate.acquireConversation(anyString(), anyString())).thenReturn(releaseLock);
        when(conversationMapper.delete(any())).thenReturn(1);
        when(messageMapper.delete(any())).thenReturn(1);
        service = new AgentConversationServiceImpl(conversationMapper, messageMapper, stateMapper, runGate);
    }

    @Test
    void shouldDeleteUnderConversationLock() {
        service.delete(CONVERSATION_ID, USER_ID);

        var order = inOrder(runGate, conversationMapper, messageMapper, stateMapper, releaseLock);
        order.verify(runGate).acquireConversation(USER_ID, CONVERSATION_ID);
        order.verify(conversationMapper).delete(any());
        order.verify(messageMapper).delete(any());
        order.verify(stateMapper).deleteBySession(USER_ID, CONVERSATION_ID);
        order.verify(releaseLock).run();
    }

    @Test
    void shouldHoldEveryLockUntilBatchTransactionCommits() {
        List<String> events = new ArrayList<>();
        TransactionTemplate transaction = new TransactionTemplate(new RecordingTransactionManager(events));
        Runnable secondRelease = mock(Runnable.class);
        when(runGate.acquireConversation(USER_ID, "c-3003")).thenReturn(secondRelease);
        doAnswer(call -> { events.add("unlock"); return null; }).when(releaseLock).run();
        doAnswer(call -> { events.add("unlock-2"); return null; }).when(secondRelease).run();

        transaction.executeWithoutResult(status -> {
            service.deleteBatch(List.of(CONVERSATION_ID, "c-3003", CONVERSATION_ID), USER_ID);
            // deleteBatch 已返回，外层事务尚未提交，锁仍必须持有
            verifyNoInteractions(releaseLock, secondRelease);
        });

        // 重复 ID 去重后每个会话只加锁、只删一次
        verify(runGate, times(1)).acquireConversation(USER_ID, CONVERSATION_ID);
        verify(stateMapper, times(1)).deleteBySession(USER_ID, CONVERSATION_ID);
        verify(stateMapper, times(1)).deleteBySession(USER_ID, "c-3003");
        assertThat(events).containsExactly("commit", "unlock", "unlock-2");
    }

    @Test
    void shouldRejectDeleteWhileConversationIsRunning() {
        when(runGate.acquireConversation(USER_ID, CONVERSATION_ID))
                .thenThrow(new ClientException("当前会话正在处理中，请稍后重试"));

        assertThatThrownBy(() -> service.delete(CONVERSATION_ID, USER_ID))
                .hasMessageContaining("当前会话正在处理中");

        // 放行就会让在途流把状态和消息写回已删会话，留下够不着的残行
        verify(conversationMapper, never()).delete(any());
        verify(messageMapper, never()).delete(any());
        verify(stateMapper, never()).deleteBySession(any(), any());
        verifyNoInteractions(releaseLock);
    }

    @Test
    void shouldRejectWholeBatchWhenOneConversationIsRunning() {
        List<String> events = new ArrayList<>();
        TransactionTemplate transaction = new TransactionTemplate(new RecordingTransactionManager(events));
        doAnswer(call -> { events.add("unlock"); return null; }).when(releaseLock).run();
        when(runGate.acquireConversation(USER_ID, "c-3003")).thenAnswer(call -> {
            verifyNoInteractions(releaseLock);
            throw new ClientException("当前会话正在处理中，请稍后重试");
        });

        assertThatThrownBy(() -> transaction.executeWithoutResult(status ->
                service.deleteBatch(List.of(CONVERSATION_ID, "c-3003"), USER_ID)))
                .hasMessageContaining("当前会话正在处理中");

        // 整批一个事务，挡下一个就全回滚，已拿到的锁回滚后释放
        assertThat(events).containsExactly("rollback", "unlock");
    }

    @Test
    void shouldReleaseAfterRollbackWhenStateDeletionFails() {
        List<String> events = new ArrayList<>();
        TransactionTemplate transaction = new TransactionTemplate(new RecordingTransactionManager(events));
        doAnswer(call -> { events.add("unlock"); return null; }).when(releaseLock).run();
        doThrow(new IllegalStateException("delete failed"))
                .when(stateMapper).deleteBySession(USER_ID, CONVERSATION_ID);

        assertThatThrownBy(() -> transaction.executeWithoutResult(status ->
                service.delete(CONVERSATION_ID, USER_ID))).hasMessage("delete failed");

        assertThat(events).containsExactly("rollback", "unlock");
    }

    @Test
    void shouldReleaseOnFailureWithoutTransaction() {
        doThrow(new IllegalStateException("delete failed"))
                .when(stateMapper).deleteBySession(USER_ID, CONVERSATION_ID);

        assertThatThrownBy(() -> service.delete(CONVERSATION_ID, USER_ID)).hasMessage("delete failed");

        verify(releaseLock).run();
    }

    @Test
    void shouldDeclareTransactionOnDeletePaths() throws NoSuchMethodException {
        // 三步删中途失败会留半删状态，注解掉了就没人拦
        assertThat(AgentConversationServiceImpl.class
                .getDeclaredMethod("delete", String.class, String.class)
                .getAnnotation(Transactional.class)).isNotNull();
        assertThat(AgentConversationServiceImpl.class
                .getDeclaredMethod("deleteBatch", List.class, String.class)
                .getAnnotation(Transactional.class)).isNotNull();
    }

    /**
     * 使用 Spring 的真实事务同步流程，只将底层数据库提交/回滚替换为记录动作。
     */
    private static class RecordingTransactionManager extends AbstractPlatformTransactionManager {
        private final List<String> events;

        RecordingTransactionManager(List<String> events) {
            this.events = events;
        }

        @Override
        protected Object doGetTransaction() {
            return new Object();
        }

        @Override
        protected void doBegin(Object transaction, TransactionDefinition definition) {
        }

        @Override
        protected void doCommit(DefaultTransactionStatus status) {
            events.add("commit");
        }

        @Override
        protected void doRollback(DefaultTransactionStatus status) {
            events.add("rollback");
        }
    }
}
