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

package com.nageoffer.ai.ragent.agent.service;

import com.nageoffer.ai.ragent.agent.controller.vo.AgentConversationVO;
import com.nageoffer.ai.ragent.agent.controller.vo.AgentMessageVO;

import java.util.List;

/**
 * Agent 会话管理。会话和消息由 Python 侧在运行时写入，这里只管查询、改名和删除
 */
public interface AgentConversationService {

    /**
     * 查询用户的会话列表
     */
    List<AgentConversationVO> listByUserId(String userId);

    /**
     * 查询会话消息列表
     */
    List<AgentMessageVO> listMessages(String conversationId, String userId);

    /**
     * 手动改标题，空白标题拒绝
     */
    void rename(String conversationId, String userId, String title);

    /**
     * 删除会话、消息及对应的 Agent 状态
     */
    void delete(String conversationId, String userId);

    /**
     * 批量删除，逐条走 delete 保证状态清理不漏
     */
    void deleteBatch(List<String> conversationIds, String userId);
}
