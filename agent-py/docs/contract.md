# Agent 对话接口契约

前端依赖的行为。样本在 `tests/fixtures/scenarios/`，场景定义在 `tests/support/scenarios.py`。

## 分工

前端只访问 Java。

| | Java（入口） | Python（执行） |
|---|---|---|
| 对话 | 登录、参数校验、会话锁、单用户和全局并发上限、转发事件流 | 输入审核、提示词、模型、工具、检索、记忆、确认卡片 |
| 业务工具 | 不参与 | 全部在 `src/ragent_agent/tools/`，商城数据库也由它读写 |
| 会话 | 列表、历史消息、改名、删除 | 运行中写入会话、消息和上下文 |
| 检索评测 `/rag/eval` | 登录、转发，只有管理员能用 | 只跑检索，返回命中的分块 |

一次对话：Java 加锁 → `POST` 给 Python → 逐个转发事件 → 收到 `finish` / `cancel` / `confirm` 时先放锁再转发。Python 保证发出这三个事件时上下文和消息都已存好。

- 用户关页面或超时：Java 通知 Python 停止，等它存完再放锁，最多等 30 秒。
- 两边连接意外断开：Python 自己停下来并存好，约 2 秒；Java 5 秒后放锁。
- Java 进程崩溃：锁 30 秒后过期，Python 发现断开后自己收尾。

Python 的接口只给 Java 用，要放在内网。地址是 `agent.service-url`，登录 token 原样带过去再校验一次：

| 接口 | 请求体 |
|---|---|
| `POST /agent/v1/chat` | `{taskId, conversationId, created, question}`，`created` 表示新会话 |
| `POST /agent/v1/chat/confirm` | `{taskId, conversationId, messageId, approved}` |
| `POST /agent/v1/stop` | `{taskId}` |
| `POST /agent/v1/eval` | `{question}` |
| `GET /agent/v1/meta`、`GET /healthz` | |
| `GET /agent/v1/tasks/{提问的消息 ID}` | 一个提问的完整过程，只能看自己的。Java 没有转发 |
| `POST /agent/v1/explore` | `{question, mode}`，不带会话地回答一次，只给管理员。Java 没有转发 |

## 前端接口

都在 `/api/ragent` 下。登录 token 放请求头 `Authorization`，没有 `Bearer` 前缀，不认 cookie。

下面这些普通用户都能用。Java 的其他接口默认只给管理员，例外写在 `UserContextInterceptor.OPEN_TO_USERS`。

| 接口 | 说明 |
|---|---|
| `GET /agent/v1/meta` | 用的什么框架和模型 |
| `GET /agent/v1/chat?question=&conversationId=` | 提问，返回事件流。不带会话 ID 就新建 |
| `POST /agent/v1/chat/confirm` | `{conversationId, messageId, approved}`，返回事件流 |
| `POST /agent/v1/stop?taskId=` | 停止 |
| `GET /agent/v1/conversations` | 会话列表，按最后活动时间倒序 |
| `GET /agent/v1/conversations/{id}/messages` | 消息列表，按 ID 升序 |
| `PUT /agent/v1/conversations/{id}/title` | `{title}` |
| `DELETE /agent/v1/conversations/{id}` | 删除 |
| `POST /agent/v1/conversations/batch-delete` | `{ids}` |

## 普通响应

`{code, message, data, requestId, success}`，HTTP 状态码一律 200。

- 成功 `code` 是 `"0"`，用户侧错误 `A000001`，系统错误 `B000001`。
- 时间是 UTC，格式 `2026-12-23T13:01:02.345Z`。

## 事件流

`event: 名字` 加 `data: JSON`，`done` 的数据是 `[DONE]`。

**建流之前的拒绝不是事件流**，而是 `application/json` 的普通响应，前端靠 `content-type` 区分：未登录、问题为空或超过 500 字、会话不存在、会话正在处理、单用户或全局名额用满、有待确认的操作、输入审核拒绝或故障。

| 事件 | 数据 | 说明 |
|---|---|---|
| `meta` | `{conversationId, taskId}` | 第一个事件 |
| `message` | `{type, delta}` | `type` 是 `answer` / `reasoning` / `error` |
| `block` | 文本块封口，或工具状态 | 见下 |
| `hint` | `{code, text}` | 达到步数、时限、用量上限，或连续多步没有进展时 `code=MAX_ITERATIONS`，原因在 `text` 里 |
| `confirm` | `{messageId, title, calls, durationMs}` | 等用户确认，和 `finish` 互斥 |
| `finish` | `{messageId, title, messageStatus, durationMs}` | 正常是 `NORMAL`，出错是 `INTERRUPTED` |
| `cancel` | 同 `finish` | 用户停止 |
| `done` | `[DONE]` | 每条出口都以它结尾，没收到前端就按断线处理 |

值为 null 的字段不出现在事件里。

### 块

思考、回答、工具、确认卡片、出错提示各是一个块，按发生顺序排列，和消息一起落库。

- **文本块封口**：`{kind, at, startedAt, endedAt, durationMs}`，不带正文。换到下一块时，先发下一块的第一个事件，再补发上一块的封口。
- **工具状态**：`pending`（模型决定调用）→ `running`（开始执行）→ `done` / `failed` / `interrupted`。等确认时库里是 `awaiting`，用户拒绝后改成 `denied`。
- 同一批工具一起开始，全部跑完后按调用顺序逐个发结束事件，`batchId` 是 `任务ID-批次序号`。
- `startedAt`、`endedAt`、`durationMs` 只有真正进入工具才有。未知工具、未解锁的工具没有。
- 工具结果最多保留 64000 字。

### 引用

回答里的 `[E3]` 是来源编号，在一个会话里连续，始终指同一段原文。指向不存在来源的编号不会发出来。用到引用时，正常结束的回答末尾由系统附上“依据”清单，写明文档、第几段和原话；它和正文一样走 `message` 事件，也一起落库。

### 确认

- 一批里只要有一个要确认，整批都不执行；卡片只列要确认的。
- 拒绝后，要确认的不执行、没有任何工具事件；同批其余的照常执行。
- 续跑不会再发 `pending`，直接从 `running` 开始，写进一条新的助手消息。原消息状态改回 `NORMAL`，里面同批其余工具仍是 `awaiting`。
- 参数从服务端状态取，前端只传同意或拒绝。

### 中断

- 停止、断线：保存已输出的内容，状态 `INTERRUPTED`。没跑完的工具记为 `interrupted`，不补发工具事件。
- 模型出错：追加一个 `error` 块；`content` 里正文和提示之间空一行。

## 数据表

`t_agent_conversation`、`t_agent_message` 是逻辑删除（`deleted`）；`t_agent_state` 物理删除，每个会话一行，只有 Python 读写。`t_agent_task` 是任务记录，每个提问一行，只有 Python 读写，会话删除后接口就查不到。`t_agent_trace` 是 trace 模式存下的链路，只有 Python 读写，留 7 天。ID 是雪花 ID，机器号通过 Redis 和 Java 统一分配。

别人的会话：查消息返回空列表，删除返回成功但什么都不做，改名和提问返回“会话不存在”。

## 其他约定

- 用户说“记住”“清空”时，如果后台正在学习记忆，最多等 15 秒，等到就执行，等不到就回复没有执行。
- 工具失败的结果，发给模型的是 `{"error": "原文"}`，展示给用户的是原文。
- 检索时用各知识库自己的向量模型，某个模型失败了，只有用它的库搜不到。
- 单用户和全局的并发上限是 `agent.max-concurrent-runs-per-user`、`agent.max-concurrent-runs`。
- Agent 服务连不上时，返回“Agent 服务暂时不可用，请稍后重试”。
