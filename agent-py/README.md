# ragent-agent

Ragent Agent 对话的执行服务：输入审核、提示词、模型、工具、检索、记忆。前端不直接访问它，登录、会话锁、限流、会话管理都在
Java 的 `agent` 模块，由 Java 转发过来。检索只有这一份，`/rag/eval` 评的也是它。分工和接口见 `docs/contract.md`。

配置直接读 `bootstrap/src/main/resources/application.yaml`，覆盖规则和 Spring 一致。没有搬过来的能力（关键词、图谱、
联网检索，Milvus，Jev 意图识别，`aliyun` / `jev` 审核，`zenmux-anthropic`）在配置里打开时会启动失败，不会静默忽略。

部署用 `agent-py/Dockerfile`，构建上下文是仓库根目录，探活 `GET /healthz`。只在内网开放，Java 通过 `agent.service-url`
（环境变量 `AGENT_SERVICEURL`）找到它，默认 `http://localhost:9091`。两边要连同一个 PostgreSQL 和 Redis。

```bash
uv sync
uv run uvicorn ragent_agent.main:app --port 9091
uv run pytest                        # 单测，本机就能跑
```

要数据库、Java 或真实模型的，放到测试机上跑（`scripts/remote.sh` 会先同步代码）：

```bash
scripts/remote.sh setup              # 首次准备
scripts/remote.sh run bash -c 'uv sync && scripts/infra.sh build && scripts/infra.sh up && scripts/infra.sh restore \
  && scripts/infra.sh model && scripts/infra.sh mcp && scripts/infra.sh agent && scripts/infra.sh agent 9092 \
  && scripts/infra.sh java && scripts/infra.sh java 9190 9092 \
  && RAGENT_AGENT_URL=http://127.0.0.1:9090 RAGENT_AGENT_URL_2=http://127.0.0.1:9190 \
     RAGENT_MODEL_URL=http://127.0.0.1:18080 RAGENT_TEST_DB=1 uv run pytest'
```

其他检查，用法见各文件开头：

| 脚本 | 看什么 |
|---|---|
| `scripts/live_check.py` | 真实模型走一遍问答、办事、停止、压缩、记忆 |
| `scripts/soak.py` | 20 路并发，锁、连接、内存有没有泄漏 |
| `scripts/check_shutdown.py` | 停机时在途对话有没有落库 |
| `gate/` | 换框架版本后的回归 |

测试机地址（`RAGENT_TEST_HOST`）和模型 key（`BAILIAN_API_KEY`）放在仓库外的
`/root/.config/ragent-agent-py/env`，不要提交。

## 契约和基线

- `docs/contract.md`：前端依赖的接口行为。
- `tests/fixtures/java/`：原来全 Java 版录下的真实行为，现在的 Java + Python 按它验收。
- `tests/fixtures/*.dump`：测试库快照，`infra.sh restore` 还原。

基线是在 `main@a8d70b8c` 上用 `scripts/record_java.py` 录的，那版 Java Agent 已经从本分支删除，要重录得先切回去。
