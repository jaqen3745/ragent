# Ragent 的 Python 服务

一个项目，两个进程：

| 进程 | 做什么 | 说明 |
|---|---|---|
| `ragent_agent`，9091 端口 | 对话、检索、业务工具 | 下面这些，接口见 `docs/contract.md` |
| `ragent_ingest`，9092 端口 | 知识库文档的解析、分块、模型加工、向量化 | 见 `docs/ingest.md` |

两个都只给 Java 调用，前端不直接访问。

## 对话服务

输入审核、提示词、模型、工具、检索、记忆。登录、会话锁、限流、会话管理都在 Java 的 `agent` 模块，由 Java 转发过来。
检索只有这一份，`/rag/eval` 评的也是它。

配置直接读 `bootstrap/src/main/resources/application.yaml`，覆盖规则和 Spring 一致。没有搬过来的能力（关键词、图谱、
联网检索，Milvus，Jev 意图识别，`aliyun` / `jev` 审核，`zenmux-anthropic`）在配置里打开时会启动失败，不会静默忽略。

业务工具在 `src/ragent_agent/tools/`，**一个函数就是一个工具**，启动时自动加载：

```python
@tool("weather_query", "查询城市天气", read_only=True)
async def weather_query(ctx: ToolContext, city: Annotated[str, Field(description="城市名称")]) -> str:
    return f"{city}今天晴"
```

加完在控制台的意图树里建一个 MCP 节点，工具 ID 填它的名字，Agent 就能用。`read_only=False` 的工具执行前会让用户确认。
规矩写在 `tools/__init__.py` 开头。外部 MCP 服务也能接，配在 `agent.mcp.servers`。

`tools/mall` 是演示商城，数据在单独的库 `ragent_bit`（配置 `agent.mall`），启动时自动建库建表，再用
`resources/database/seed/ragent-seed.sh bit` 灌数据。这个库连不上时只是商城的工具用不了，不影响其他对话。

## 运行

部署用 `agent-py/Dockerfile`，构建上下文是仓库根目录，探活 `GET /healthz`。两个进程用同一个镜像，入库服务换一下启动命令，
写在 Dockerfile 末尾。只在内网开放，Java 靠这两个配置找到它们：

- 对话：`agent.service-url`（环境变量 `AGENT_SERVICEURL`），默认 `http://localhost:9091`。要和 Java 连同一个 PostgreSQL 和 Redis。
- 入库：`rag.ingestion.service-url`（`RAG_INGESTION_SERVICEURL`），默认 `http://localhost:9092`。不连数据库；口令
  `RAG_INGESTION_SERVICETOKEN` 两边要一样，正式环境要换掉默认值。

```bash
uv sync
uv run uvicorn ragent_agent.main:app --port 9091
uv run uvicorn ragent_ingest.main:app --port 9092
uv run pytest                        # 单测，本机就能跑
```

要数据库、Java 或真实模型的，放到测试机上跑（`scripts/remote.sh` 会先同步代码）：

```bash
scripts/remote.sh setup              # 首次准备
scripts/remote.sh run bash -c 'uv sync && scripts/infra.sh build && scripts/infra.sh up && scripts/infra.sh restore \
  && scripts/infra.sh model && scripts/infra.sh agent && scripts/infra.sh agent 9092 \
  && scripts/infra.sh java && scripts/infra.sh java 9190 9092 \
  && RAGENT_AGENT_URL=http://127.0.0.1:9090 RAGENT_AGENT_URL_2=http://127.0.0.1:9190 \
     RAGENT_MODEL_URL=http://127.0.0.1:18080 RAGENT_TEST_DB=1 uv run pytest'
```

入库的完整流程（上传、分块、改分块、启停、定时刷新）另外测，模型和 MinerU 都用假的：

```bash
scripts/remote.sh run bash -c 'export AGENT_MODEL_URL=http://127.0.0.1:18081 JAVA_MODEL_URL=http://127.0.0.1:18081 \
    MINERU_API_KEY=test MINERU_APIURL=http://127.0.0.1:18081/api/v4 MINERU_POLLINTERVALSECONDS=1 \
  && scripts/infra.sh up && scripts/infra.sh fakes && scripts/infra.sh ingest && scripts/infra.sh java \
  && RAGENT_INGEST_JAVA_URL=http://127.0.0.1:9090 uv run pytest tests/ingest'
```

`tests/ingest/test_faults.py` 会杀掉服务再看能不能恢复，要另外加 `RAGENT_INGEST_FAULTS=1`，用法见文件开头。

其他检查，用法见各文件开头：

| 脚本 | 看什么 |
|---|---|
| `scripts/live_check.py` | 真实模型走一遍问答、办事、停止、压缩、记忆 |
| `scripts/ingest_check.py` | 真实模型、真实 MinerU 解析文件的效果 |
| `scripts/soak.py` | 20 路并发，锁、连接、内存有没有泄漏 |
| `scripts/check_shutdown.py` | 停机时在途对话有没有落库 |
| `gate/` | 换框架版本后的回归 |

测试机地址（`RAGENT_TEST_HOST`）和模型 key（`BAILIAN_API_KEY`）放在仓库外的
`/root/.config/ragent-agent-py/env`，不要提交。

## 契约和基线

- `docs/contract.md`：前端依赖的接口行为。
- `tests/fixtures/java/`：原来全 Java 版录下的真实行为，现在的 Java + Python 按它验收。
- `tests/fixtures/ingest/`：入库的样本和 Java 版的结果。样本由 `scripts/ingest_samples.py` 生成；录制程序 `IngestBaselineRecorder` 和
  那版解析代码在提交 `b833792c`。
- `tests/fixtures/*.dump`：测试库快照，`infra.sh restore` 还原。

基线录自全 Java 版。那版代码和录制脚本 `scripts/record_java.py` 都在提交 `bbe2d1d7`，要重录就切回那里。
