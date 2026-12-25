# 接口文档

项目对外的 HTTP 接口都在 Java 端，共 82 个，端口 `9090`，统一前缀 `/api/ragent`。Python 的两个服务只给内部调用。

## Java 对外接口

**对话**

```
GET    /agent/v1/chat                                   提问（SSE 流式）
POST   /agent/v1/chat/confirm                           确认后继续（SSE）
POST   /agent/v1/stop                                   停止生成
GET    /agent/v1/meta                                   智能体元信息
GET    /agent/v1/conversations                          会话列表
GET    /agent/v1/conversations/{id}/messages            会话消息
PUT    /agent/v1/conversations/{id}/title               改标题
DELETE /agent/v1/conversations/{id}                     删会话
POST   /agent/v1/conversations/batch-delete             批量删
```

**知识库**

```
GET/POST        /knowledge-base
GET/PUT/DELETE  /knowledge-base/{kb-id}

# 文档
GET             /knowledge-base/{kb-id}/docs
POST            /knowledge-base/{kb-id}/docs/upload
GET             /knowledge-base/docs/search
GET             /knowledge-base/docs/ingestion-spec-schema
GET/PUT/DELETE  /knowledge-base/docs/{docId}
POST            /knowledge-base/docs/{docId}/chunk       触发分块
PATCH           /knowledge-base/docs/{docId}/enable
GET             /knowledge-base/docs/{docId}/chunk-logs | preview | file

# 分块
GET/POST        /knowledge-base/docs/{doc-id}/chunks
PUT/DELETE      /knowledge-base/docs/{doc-id}/chunks/{chunk-id}
PATCH           /knowledge-base/docs/{doc-id}/chunks/{chunk-id}/enable
PATCH           /knowledge-base/docs/{doc-id}/chunks/batch-enable

# 数据通道与检索评测
GET/POST        /ingestion/pipelines
PUT/DELETE      /ingestion/pipelines/{id}
GET             /rag/eval                                只检索，不作答
```

**智能体配置**

```
GET/POST        /agents
PUT/DELETE      /agents/{id}
POST            /agents/{id}/activate
GET             /agents/{id}/prompts
PUT             /agents/{id}/prompts/{slotKey}
GET             /agents/prompt-slots/{slotKey}/default

GET/POST        /agent-skills
GET             /agent-skills/tool-options
GET/PUT/DELETE  /agent-skills/{id}
POST            /agent-skills/{id}/enabled

GET             /intent-tree/trees
POST            /intent-tree
PUT/DELETE      /intent-tree/{id}
POST            /intent-tree/batch/enable | disable | delete

GET/POST        /mappings                                术语映射
PUT/DELETE      /mappings/{id}
```

**用户与系统**

```
POST            /auth/login | /auth/logout
GET             /user/me
PUT             /user/password
GET/POST        /users
PUT/DELETE      /users/{id}

GET/POST        /sample-questions
GET             /sample-questions/random
PUT/DELETE      /sample-questions/{id}

GET             /admin/dashboard/overview | performance | trends
GET             /biz-change-logs、/biz-change-logs/{id}   变更日志
GET             /system/settings
```

## Python 内部接口

**`ragent_agent`（对话执行，端口 `9091`）**

```
POST  /agent/v1/chat | chat/confirm | stop
POST  /agent/v1/eval
GET   /agent/v1/meta
GET   /agent/v1/tasks/{question_message_id}   一次提问的完整过程，只能看自己的
POST  /agent/v1/explore                       不带会话直接问答，仅管理员
GET   /healthz
```

**`ragent_ingest`（文档入库）**

```
POST  /ingest/v1/documents
POST  /ingest/v1/embeddings
POST  /ingest/v1/pipelines/validate
GET   /healthz
```

`/tasks/{id}` 和 `/explore` 这两个，Java 端没有转发，要直接访问 `9091` 才能用。

以上按路由注解整理。
