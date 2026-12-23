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

package com.nageoffer.ai.ragent.rag.core.graph;

import cn.hutool.core.util.StrUtil;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.nageoffer.ai.ragent.rag.config.GraphProperties;
import lombok.extern.slf4j.Slf4j;
import okhttp3.HttpUrl;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.function.Predicate;

/**
 * LightRAG 微服务 HTTP 客户端
 * <p>
 * 封装对 LightRAG server（默认 :9621）的调用：文档写入、删除，后台图谱可视化
 * 仅当 rag.graph.type=lightrag 时注册；任何调用失败都只记 warn，绝不阻断入库
 */
@Slf4j
@Component
@ConditionalOnProperty(prefix = "rag.graph", name = "type", havingValue = "lightrag")
public class LightRagClient {

    private static final MediaType JSON = MediaType.parse("application/json");

    private final OkHttpClient httpClient;
    private final ObjectMapper objectMapper;
    private final GraphProperties properties;

    public LightRagClient(@Qualifier("syncHttpClient") OkHttpClient httpClient,
                          ObjectMapper objectMapper,
                          GraphProperties properties) {
        this.httpClient = httpClient;
        this.objectMapper = objectMapper;
        this.properties = properties;
    }

    /**
     * 拉取图谱子图，供后台可视化用（只读，与 retrieve 的证据召回相互独立）
     * <p>
     * label 为起点实体名，传 "*" 取全图；服务端按「到起点跳数 + 节点度数」优先级在 maxNodes 处截断，
     * 返回原始 {@code {nodes,edges,is_truncated}} 结构，交由上层映射为前端视图；失败降级 null
     *
     * @param label    起点实体名，"*" 表示全图
     * @param maxDepth 子图最大深度
     * @param maxNodes 最大节点数（服务端上限 1000）
     */
    public JsonNode fetchGraph(String label, int maxDepth, int maxNodes) {
        try {
            HttpUrl base = HttpUrl.parse(url("/graphs"));
            if (base == null) {
                return null;
            }
            HttpUrl target = base.newBuilder()
                    .addQueryParameter("label", StrUtil.isNotBlank(label) ? label : "*")
                    .addQueryParameter("max_depth", String.valueOf(Math.max(1, maxDepth)))
                    .addQueryParameter("max_nodes", String.valueOf(Math.max(1, maxNodes)))
                    .build();
            return execute(auth(new Request.Builder().url(target).get()), "/graphs");
        } catch (Exception e) {
            log.warn("LightRAG 图谱拉取失败 label={}: {}", label, e.getMessage());
            return null;
        }
    }

    /**
     * 检索实体标签，供可视化的实体搜索框用
     * <p>
     * keyword 为空取热门标签（作为进入图谱的默认入口），否则按关键字模糊搜索；防御式兼容返回纯字符串或对象元素
     *
     * @param keyword 关键字，空则取热门
     * @param limit   返回上限
     */
    public List<String> fetchLabels(String keyword, int limit) {
        try {
            boolean popular = StrUtil.isBlank(keyword);
            HttpUrl base = HttpUrl.parse(url(popular ? "/graph/label/popular" : "/graph/label/search"));
            if (base == null) {
                return List.of();
            }
            HttpUrl.Builder builder = base.newBuilder();
            if (popular) {
                builder.addQueryParameter("limit", String.valueOf(clamp(limit, 300, 1000)));
            } else {
                builder.addQueryParameter("q", keyword)
                        .addQueryParameter("limit", String.valueOf(clamp(limit, 50, 100)));
            }
            JsonNode root = execute(auth(new Request.Builder().url(builder.build()).get()), "labels");
            List<String> labels = new ArrayList<>();
            if (root != null && root.isArray()) {
                for (JsonNode node : root) {
                    String value = node.isTextual()
                            ? node.asText("")
                            : node.path("label").asText(node.path("name").asText(""));
                    if (StrUtil.isNotBlank(value)) {
                        labels.add(value);
                    }
                }
            }
            return labels;
        } catch (Exception e) {
            log.warn("LightRAG 标签检索失败 keyword={}: {}", keyword, e.getMessage());
            return List.of();
        }
    }

    /**
     * 取值兜底并封顶：非正值回退 fallback，超出 max 截到 max
     */
    private int clamp(int value, int fallback, int max) {
        int v = value > 0 ? value : fallback;
        return Math.min(v, max);
    }

    /**
     * 写入 / 更新一篇文档到图谱
     * <p>
     * file_source 编码来源标识（如 docId），供检索时按 file_path 回溯文档归属
     *
     * @param text       文档全文
     * @param fileSource 来源标识（建议传 docId）
     */
    public void insertText(String text, String fileSource) {
        if (StrUtil.isBlank(text)) {
            return;
        }
        try {
            ObjectNode body = objectMapper.createObjectNode();
            body.put("text", text);
            if (StrUtil.isNotBlank(fileSource)) {
                body.put("file_source", fileSource);
            }
            post("/documents/text", body);
        } catch (Exception e) {
            log.warn("LightRAG 文档写入失败 file_source={}: {}", fileSource, e.getMessage());
        }
    }

    /**
     * 删除某文档的图谱数据（按 docId 匹配 file_path）
     * <p>
     * docId 全局唯一（雪花），作为 token 落在 file_path 中，不受服务端 basename 归一化影响，匹配稳
     */
    public void deleteByDoc(String docId) {
        if (StrUtil.isBlank(docId)) {
            return;
        }
        deleteMatching(filePath -> filePath.contains(docId), "docId=" + docId);
    }

    /**
     * 删除某知识库的全部图谱数据
     * <p>
     * 按 {@link GraphFileSource#parse} 解析出的库名等值匹配：库名可互为前缀（kb 与 kb_hr 合法共存），
     * 子串匹配会连带删光别库的图谱数据且不可逆
     */
    public void deleteByCollection(String collectionName) {
        if (StrUtil.isBlank(collectionName)) {
            return;
        }
        deleteMatching(filePath -> {
            GraphFileSource source = GraphFileSource.parse(filePath);
            return source != null && collectionName.equals(source.collectionName());
        }, "collection=" + collectionName);
    }

    /**
     * 列举文档、按 file_path 谓词匹配出 LightRAG doc_id 后批量删除
     * <p>
     * LightRAG 删除按其内部 doc_id（内容派生），故先 GET /documents 反查、再 DELETE /documents/delete_document；
     * 全量列举后在内存匹配，语料很大时可改用 /documents/paginated 过滤。best-effort，任一步异常只记 warn
     */
    private void deleteMatching(Predicate<String> filePathMatch, String logKey) {
        try {
            JsonNode docs = get("/documents");
            if (docs == null) {
                return;
            }
            List<String> docIds = new ArrayList<>();
            JsonNode statuses = docs.path("statuses");
            if (statuses.isObject()) {
                statuses.forEach(group -> {
                    if (group.isArray()) {
                        for (JsonNode d : group) {
                            String filePath = d.path("file_path").asText("");
                            if (StrUtil.isNotBlank(filePath) && filePathMatch.test(filePath)) {
                                String id = d.path("id").asText("");
                                if (StrUtil.isNotBlank(id)) {
                                    docIds.add(id);
                                }
                            }
                        }
                    }
                });
            }
            if (docIds.isEmpty()) {
                return;
            }
            ObjectNode body = objectMapper.createObjectNode();
            body.set("doc_ids", objectMapper.valueToTree(docIds));
            delete("/documents/delete_document", body);
        } catch (Exception e) {
            log.warn("LightRAG 文档删除失败 {}: {}", logKey, e.getMessage());
        }
    }

    private JsonNode post(String path, JsonNode body) throws Exception {
        return execute(auth(new Request.Builder().url(url(path))
                .post(RequestBody.create(objectMapper.writeValueAsString(body), JSON))), path);
    }

    private JsonNode get(String path) throws Exception {
        return execute(auth(new Request.Builder().url(url(path)).get()), path);
    }

    private JsonNode delete(String path, JsonNode body) throws Exception {
        return execute(auth(new Request.Builder().url(url(path))
                .delete(RequestBody.create(objectMapper.writeValueAsString(body), JSON))), path);
    }

    private String url(String path) {
        return StrUtil.removeSuffix(properties.getLightrag().getBaseUrl(), "/") + path;
    }

    /**
     * 本地部署默认无 Key，仅在显式配置时附带鉴权头
     */
    private Request.Builder auth(Request.Builder builder) {
        String apiKey = properties.getLightrag().getApiKey();
        if (StrUtil.isNotBlank(apiKey)) {
            builder.header("X-API-Key", apiKey);
        }
        return builder;
    }

    /**
     * 统一执行：非 2xx / 空响应返回 null，异常向上抛由调用方降级
     */
    private JsonNode execute(Request.Builder builder, String path) throws Exception {
        try (Response response = httpClient.newCall(builder.build()).execute()) {
            if (!response.isSuccessful()) {
                log.warn("LightRAG 请求失败 path={}, code={}", path, response.code());
                return null;
            }
            String bodyStr = response.body() != null ? response.body().string() : "";
            return StrUtil.isNotBlank(bodyStr) ? objectMapper.readTree(bodyStr) : null;
        }
    }
}
