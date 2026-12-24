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

import cn.dev33.satoken.stp.StpUtil;
import com.nageoffer.ai.ragent.agent.config.AgentProperties;
import com.nageoffer.ai.ragent.agent.controller.vo.AgentMetaVO;
import com.nageoffer.ai.ragent.agent.service.handler.AgentRunGate;
import com.nageoffer.ai.ragent.agent.service.handler.AgentServiceClient;
import com.nageoffer.ai.ragent.framework.context.LoginUser;
import com.nageoffer.ai.ragent.framework.context.UserContext;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.framework.exception.ServiceException;
import mockwebserver3.Dispatcher;
import mockwebserver3.MockResponse;
import mockwebserver3.MockResponseBody;
import mockwebserver3.MockWebServer;
import mockwebserver3.RecordedRequest;
import mockwebserver3.SocketEffect;
import okio.BufferedSink;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.MockedStatic;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.stream.Collectors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 用一个假的 Python 服务看 Java 这一侧：请求怎么转、事件怎么回、锁什么时候放
 */
class AgentChatServiceImplTest {

    private static final String USER = "u-1001";
    private static final String TOKEN = "token-1";

    private final ObjectMapper objectMapper = new JsonMapper();
    /**
     * 发给前端的事件和放锁动作，按发生顺序
     */
    private final List<String> log = new CopyOnWriteArrayList<>();
    private MockWebServer python;
    private AgentRunGate gate;
    private AgentServiceClient client;
    private AgentChatServiceImpl service;
    private MockedStatic<StpUtil> login;

    @BeforeEach
    void setUp() throws IOException {
        python = new MockWebServer();
        python.start();
        AgentProperties properties = new AgentProperties();
        properties.setServiceUrl("http://127.0.0.1:" + python.getPort());
        gate = mock(AgentRunGate.class);
        when(gate.acquire(anyString(), anyString(), anyString())).thenReturn(() -> log.add("unlock"));
        client = new AgentServiceClient(properties, objectMapper);
        service = new AgentChatServiceImpl(gate, client);
        UserContext.set(LoginUser.builder().userId(USER).build());
        login = mockStatic(StpUtil.class);
        login.when(StpUtil::getTokenValue).thenReturn(TOKEN);
    }

    @AfterEach
    void tearDown() {
        login.close();
        UserContext.clear();
        service.shutdown();
        python.close();
    }

    @Test
    void shouldRelayEventsAndUnlockBeforeTheTerminalEvent() throws Exception {
        python.enqueue(stream("event:meta\ndata:{\"taskId\":\"1\"}\n\nevent:message\ndata:{\"delta\":\"你好\"}\n\n"
                + "event:finish\ndata:{}\n\nevent:done\ndata:[DONE]\n\n"));
        Browser browser = new Browser();

        service.streamChat("在吗", null, browser);

        assertThat(browser.closed.await(5, TimeUnit.SECONDS)).isTrue();
        assertThat(log).containsExactly("meta {\"taskId\":\"1\"}", "message {\"delta\":\"你好\"}", "unlock",
                "finish {}", "done [DONE]");
        RecordedRequest request = python.takeRequest();
        JsonNode body = objectMapper.readTree(request.getBody().utf8());
        assertThat(request.getTarget()).isEqualTo("/agent/v1/chat");
        assertThat(request.getHeaders().get("Authorization")).isEqualTo(TOKEN);
        assertThat(body.path("question").asString()).isEqualTo("在吗");
        assertThat(body.path("created").asBoolean()).isTrue();
        // 锁的是同一个会话、同一个任务
        verify(gate).acquire(USER, body.path("taskId").asString(), body.path("conversationId").asString());
    }

    @Test
    void shouldKeepExistingConversationId() throws Exception {
        python.enqueue(stream("event:done\ndata:[DONE]\n\n"));

        service.streamChat("接着说", "c-1", new Browser());

        JsonNode body = objectMapper.readTree(python.takeRequest().getBody().utf8());
        assertThat(body.path("conversationId").asString()).isEqualTo("c-1");
        assertThat(body.path("created").asBoolean()).isFalse();
    }

    @Test
    void shouldForwardOnlyTheDecisionOnConfirm() throws Exception {
        python.enqueue(stream("event:done\ndata:[DONE]\n\n"));

        service.confirmPendingTool("c-1", "m-1", true, new Browser());

        RecordedRequest request = python.takeRequest();
        assertThat(request.getTarget()).isEqualTo("/agent/v1/chat/confirm");
        JsonNode body = objectMapper.readTree(request.getBody().utf8());
        assertThat(body.path("messageId").asString()).isEqualTo("m-1");
        assertThat(body.path("approved").asBoolean()).isTrue();
        assertThatThrownBy(() -> service.confirmPendingTool("c-1", " ", true, new Browser()))
                .isInstanceOf(ClientException.class).hasMessage("确认参数不完整");
    }

    @Test
    void shouldReportRejectionAsPlainErrorAndUnlock() {
        python.enqueue(json("{\"code\":\"A000001\",\"message\":\"会话不存在\",\"data\":null}"));
        assertThatThrownBy(() -> service.streamChat("在吗", "c-1", new Browser()))
                .isInstanceOf(ClientException.class).hasMessage("会话不存在");
        assertThat(log).containsExactly("unlock");

        python.enqueue(json("{\"code\":\"B000001\",\"message\":\"系统执行出错\",\"data\":null}"));
        assertThatThrownBy(() -> service.streamChat("在吗", "c-1", new Browser()))
                .isInstanceOf(ServiceException.class).hasMessage("系统执行出错");
        assertThat(log).containsExactly("unlock", "unlock");
    }

    @Test
    void shouldUnlockWhenPythonIsDown() {
        python.close();
        assertThatThrownBy(() -> service.streamChat("在吗", null, new Browser()))
                .isInstanceOf(ServiceException.class).hasMessageContaining("暂时不可用");
        assertThat(log).containsExactly("unlock");
    }

    @Test
    void shouldUnlockWhenStreamBreaksHalfway() throws Exception {
        python.enqueue(stream("event:meta\ndata:{}\n\n"));
        Browser browser = new Browser();

        service.streamChat("在吗", null, browser);

        assertThat(browser.closed.await(5, TimeUnit.SECONDS)).isTrue();
        assertThat(log).containsExactly("meta {}", "unlock");
    }

    @Test
    void shouldGivePythonTimeToSaveWhenTheConnectionIsCut() throws Exception {
        python.enqueue(stream("event:meta\ndata:{}\n\n" + "x".repeat(100_000)).newBuilder()
                .onResponseBody(new SocketEffect.CloseSocket()).build());
        Browser browser = new Browser();

        service.streamChat("在吗", null, browser);

        // 前端马上知道断了，锁晚几秒再放
        assertThat(browser.closed.await(3, TimeUnit.SECONDS)).isTrue();
        assertThat(log).doesNotContain("unlock");
        for (int i = 0; i < 80 && !log.contains("unlock"); i++) {
            Thread.sleep(100);
        }
        assertThat(log).contains("unlock");
    }

    @Test
    void shouldHoldTheLockUntilPythonHasSavedWhenTheUserLeaves() throws Exception {
        CountDownLatch stopped = new CountDownLatch(1);
        CountDownLatch saved = new CountDownLatch(1);
        List<String> targets = new CopyOnWriteArrayList<>();
        python.setDispatcher(new Dispatcher() {
            @Override
            public MockResponse dispatch(RecordedRequest request) {
                targets.add(request.getTarget() + " " + request.getBody().utf8());
                if (request.getTarget().endsWith("/stop")) {
                    stopped.countDown();
                    return json("{\"code\":\"0\",\"data\":null}");
                }
                return new MockResponse.Builder().addHeader("Content-Type", "text/event-stream")
                        .body(new MockResponseBody() {
                            @Override
                            public long getContentLength() {
                                return -1;
                            }

                            @Override
                            public void writeTo(BufferedSink sink) throws IOException {
                                sink.writeUtf8("event:meta\ndata:{}\n\n").flush();
                                await(saved);
                                sink.writeUtf8("event:cancel\ndata:{}\n\nevent:done\ndata:[DONE]\n\n").flush();
                            }
                        }).build();
            }
        });
        Browser browser = new Browser();
        browser.gone = true;

        service.streamChat("在吗", null, browser);

        assertThat(stopped.await(5, TimeUnit.SECONDS)).isTrue();
        String taskId = objectMapper.readTree(targets.get(0).split(" ", 2)[1]).path("taskId").asString();
        assertThat(targets.get(1)).isEqualTo("/agent/v1/stop {\"taskId\":\"" + taskId + "\"}");
        Thread.sleep(200);
        assertThat(log).isEmpty();
        saved.countDown();
        for (int i = 0; i < 50 && log.isEmpty(); i++) {
            Thread.sleep(100);
        }
        assertThat(log).containsExactly("unlock");
    }

    @Test
    void shouldPassStopResultThrough() {
        python.enqueue(json("{\"code\":\"0\",\"data\":null}"));
        service.stopTask("9");
        python.enqueue(json("{\"code\":\"A000001\",\"message\":\"任务不存在或已结束\"}"));
        assertThatThrownBy(() -> service.stopTask("9")).isInstanceOf(ClientException.class).hasMessage("任务不存在或已结束");
    }

    @Test
    void shouldReportUnavailableWhenReplyIsNotJson() {
        python.enqueue(json("{\"code\":\"0\",\"da"));
        assertThatThrownBy(() -> client.get("/agent/v1/meta", AgentMetaVO.class, TOKEN)).isInstanceOf(ServiceException.class);
    }

    @Test
    void shouldReadMeta() {
        python.enqueue(json("{\"code\":\"0\",\"data\":{\"framework\":\"Pydantic AI\",\"model\":\"m\"}}"));
        AgentMetaVO meta = client.get("/agent/v1/meta", AgentMetaVO.class, TOKEN);
        assertThat(meta).isEqualTo(new AgentMetaVO("Pydantic AI", "m"));
    }

    private static void await(CountDownLatch latch) {
        try {
            assertThat(latch.await(5, TimeUnit.SECONDS)).isTrue();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private static MockResponse stream(String body) {
        return new MockResponse.Builder().addHeader("Content-Type", "text/event-stream; charset=utf-8").body(body).build();
    }

    private static MockResponse json(String body) {
        return new MockResponse.Builder().addHeader("Content-Type", "application/json").body(body).build();
    }

    /**
     * 记下收到的事件；gone 时像关掉页面一样发送失败
     */
    private final class Browser extends SseEmitter {

        final CountDownLatch closed = new CountDownLatch(1);
        volatile boolean gone;
        private final List<Runnable> onCompletion = new CopyOnWriteArrayList<>();

        @Override
        public void send(SseEventBuilder builder) throws IOException {
            if (gone) {
                throw new IOException("Broken pipe");
            }
            String frame = builder.build().stream().map(part -> String.valueOf(part.getData())).collect(Collectors.joining());
            log.add(frame.trim().replace("event:", "").replace("\ndata:", " "));
        }

        @Override
        public synchronized void onCompletion(Runnable callback) {
            onCompletion.add(callback);
        }

        @Override
        public void complete() {
            closed.countDown();
            onCompletion.forEach(Runnable::run);
        }

        @Override
        public void completeWithError(Throwable ex) {
            complete();
        }
    }
}
