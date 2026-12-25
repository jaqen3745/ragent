# 核心接口

我认为核心的是两条链路：**问答**和**知识入库**。没有它们系统就不成立，复杂度也大多在这里。

## 第一档：问答

| 接口 | 为什么重要 |
|---|---|
| `GET /agent/v1/chat` | 最核心的一个。Java 的加锁、限流、流式转发，Python 的检索、工具调用、记忆，都挂在它后面 |
| `POST /agent/v1/chat/confirm` | 工具执行前停下等用户确认，确认后接着跑 |
| `POST /agent/v1/stop` | 中途停止 |

## 第一档：知识入库

| 接口 | 为什么重要 |
|---|---|
| `POST /knowledge-base/{kb-id}/docs/upload` | 文档从这里进来 |
| `POST /knowledge-base/docs/{docId}/chunk` | 触发处理，背后由 Python 做解析、分块和向量化 |

## 第二档：调回答质量

- `GET /rag/eval`：只跑检索，用来分清是“没查到”还是“查到了没答好”。
- `GET /agent/v1/tasks/{question_message_id}`：看一次提问里 Agent 的计划、行动、结论和依据。
- `PUT /agents/{id}/prompts/{slotKey}`，以及意图树、术语映射：不改代码就能调整回答行为。

其余的用户、会话、示例问题、大盘、日志等，大多是常规的增删改查，可以后看。

想弄懂这个项目的话，从 `chat` 这一个接口顺着往下读，收获最大。
