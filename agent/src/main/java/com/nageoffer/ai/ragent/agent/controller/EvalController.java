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

package com.nageoffer.ai.ragent.agent.controller;

import cn.dev33.satoken.stp.StpUtil;
import com.nageoffer.ai.ragent.agent.controller.vo.EvalVO;
import com.nageoffer.ai.ragent.agent.service.handler.AgentServiceClient;
import com.nageoffer.ai.ragent.framework.convention.Result;
import com.nageoffer.ai.ragent.framework.web.Results;
import lombok.RequiredArgsConstructor;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * 检索评测接口，只跑检索不作答。检索在 agent-py，评的就是线上用的那份代码
 */
@RestController
@RequiredArgsConstructor
@ConditionalOnProperty(prefix = "ragent.eval", name = "enabled", havingValue = "true")
public class EvalController {

    private final AgentServiceClient agentService;

    @GetMapping("/rag/eval")
    public Result<EvalVO> evaluate(@RequestParam String question) {
        return Results.success(agentService.post("/agent/v1/eval", Map.of("question", question), EvalVO.class, StpUtil.getTokenValue()));
    }
}
