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

package com.nageoffer.ai.ragent.agent.service.handler;

import cn.hutool.core.util.StrUtil;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.nageoffer.ai.ragent.agent.config.AgentProperties;
import com.nageoffer.ai.ragent.framework.errorcode.BaseErrorCode;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.framework.exception.ServiceException;
import lombok.extern.slf4j.Slf4j;
import okhttp3.Call;
import okhttp3.ConnectionPool;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import org.springframework.stereotype.Component;

import java.io.Closeable;
import java.io.IOException;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/**
 * 调用 Python 版 Agent 服务（agent-py）。登录 token 原样带过去，由它自己再校验一次
 */
@Slf4j
@Component
public class AgentServiceClient {

    private static final MediaType JSON = MediaType.get("application/json");
    private static final String EVENT_STREAM = "text/event-stream";
    private static final String UNAVAILABLE = "Agent 服务暂时不可用，请稍后重试";

    private final AgentProperties agentProperties;
    private final ObjectMapper objectMapper;
    private final OkHttpClient streamClient;
    private final OkHttpClient callClient;

    public AgentServiceClient(AgentProperties agentProperties, ObjectMapper objectMapper) {
        this.agentProperties = agentProperties;
        this.objectMapper = objectMapper;
        // 不重试、不复用空闲连接：提问重发一次就会多跑一轮
        this.streamClient = new OkHttpClient.Builder()
                .connectionPool(new ConnectionPool(0, 1, TimeUnit.SECONDS))
                .retryOnConnectionFailure(false)
                .connectTimeout(Duration.ofSeconds(3))
                .readTimeout(Duration.ZERO)
                .build();
        this.callClient = streamClient.newBuilder().callTimeout(Duration.ofSeconds(15)).build();
    }

    /**
     * 发起一次运行。对方在建流前拒绝时会转成异常抛出，前端收到的仍是普通 JSON 响应
     */
    public EventStream open(String path, Object body, String token) {
        Call call = streamClient.newCall(post(path, body, token));
        Response response = execute(call);
        if (StrUtil.startWith(response.header("Content-Type"), EVENT_STREAM)) {
            return new EventStream(call, response);
        }
        readResult(response);
        throw new ServiceException(UNAVAILABLE);
    }

    public void stop(String taskId, String token) {
        readResult(execute(callClient.newCall(post("/agent/v1/stop", Map.of("taskId", taskId), token))));
    }

    public <T> T get(String path, Class<T> type, String token) {
        return convert(path, readResult(execute(callClient.newCall(request(path, token).build()))), type);
    }

    /**
     * 等到有结果为止，不设总时限：耗时取决于 Python 侧的模型调用，那边有自己的超时
     */
    public <T> T post(String path, Object body, Class<T> type, String token) {
        return convert(path, readResult(execute(streamClient.newCall(post(path, body, token)))), type);
    }

    private <T> T convert(String path, JsonNode data, Class<T> type) {
        try {
            return objectMapper.treeToValue(data, type);
        } catch (JsonProcessingException e) {
            throw unavailable(path, e);
        }
    }

    private Request post(String path, Object body, String token) {
        try {
            return request(path, token).post(RequestBody.create(objectMapper.writeValueAsBytes(body), JSON)).build();
        } catch (JsonProcessingException e) {
            throw new IllegalStateException(e);
        }
    }

    private Request.Builder request(String path, String token) {
        return new Request.Builder().url(agentProperties.getServiceUrl() + path).header("Authorization", token);
    }

    private Response execute(Call call) {
        try {
            return call.execute();
        } catch (IOException e) {
            throw unavailable(call.request().url().encodedPath(), e);
        }
    }

    /**
     * 取出普通响应里的 data，失败按原错误码抛出
     */
    private JsonNode readResult(Response response) {
        String path = response.request().url().encodedPath();
        JsonNode result;
        try (response) {
            result = objectMapper.readTree(response.body().bytes());
        } catch (IOException e) {
            throw unavailable(path, e);
        }
        String code = result.path("code").asText();
        if ("0".equals(code)) {
            return result.path("data");
        }
        String message = result.path("message").asText(UNAVAILABLE);
        if (BaseErrorCode.CLIENT_ERROR.code().equals(code)) {
            throw new ClientException(message);
        }
        log.error("Agent 服务返回错误, path: {}, status: {}, code: {}, message: {}", path, response.code(), code, message);
        throw new ServiceException(message);
    }

    private static ServiceException unavailable(String path, Exception cause) {
        log.error("调用 Agent 服务失败, path: {}", path, cause);
        return new ServiceException(UNAVAILABLE);
    }

    public record Event(String name, String data) {
    }

    /**
     * 一次运行的事件流
     */
    public static final class EventStream implements Closeable {

        private final Call call;
        private final Response response;

        private EventStream(Call call, Response response) {
            this.call = call;
            this.response = response;
        }

        /**
         * 读下一个事件，流结束时返回 null。对方每个事件固定是 event、data 各一行
         */
        public Event next() throws IOException {
            String name = null;
            String line;
            while ((line = response.body().source().readUtf8Line()) != null) {
                if (line.startsWith("event:")) {
                    name = line.substring("event:".length()).trim();
                } else if (line.startsWith("data:")) {
                    return new Event(name, line.substring("data:".length()).trim());
                }
            }
            return null;
        }

        /**
         * 强行断开，可以在别的线程调用，正在读的一方会收到 IOException
         */
        public void cancel() {
            call.cancel();
        }

        @Override
        public void close() {
            response.close();
        }
    }
}
