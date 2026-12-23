# ragent-agent

Ragent Agent 对话链路的 Python 实现，替换 Java 的 `agent` 模块。入库、控制台、看板和 `mcp-server` 仍在 Java。

配置直接读 `bootstrap/src/main/resources/application.yaml`，覆盖规则和 Spring 一致。没有搬过来的能力（关键词、图谱、
联网检索，Milvus，`aliyun` / `jev` 审核，`zenmux-anthropic`）在配置里打开时会启动失败，不会静默忽略。

部署用 `agent-py/Dockerfile`，构建上下文是仓库根目录。探活 `GET /healthz`。前面的网关要关闭对 `/api/ragent/agent/v1/`
的响应缓冲，读超时不小于 900 秒。

```bash
uv sync
uv run pytest                        # 单测，本机就能跑
```

要数据库、Java 或真实模型的，放到测试机上跑（`scripts/remote.sh` 会先同步代码）：

```bash
scripts/remote.sh setup              # 首次准备
scripts/remote.sh run bash -c 'uv sync && scripts/infra.sh build && scripts/infra.sh up && scripts/infra.sh restore \
  && scripts/infra.sh model && scripts/infra.sh mcp && scripts/infra.sh agent && scripts/infra.sh agent 9092 \
  && RAGENT_AGENT_URL=http://127.0.0.1:9091 RAGENT_AGENT_URL_2=http://127.0.0.1:9092 \
     RAGENT_MODEL_URL=http://127.0.0.1:18080 RAGENT_TEST_DB=1 uv run pytest'
```

其他检查，用法见各文件开头：

| 脚本 | 看什么 |
|---|---|
| `scripts/live_check.py` | 真实模型走一遍问答、办事、停止、压缩、记忆 |
| `scripts/soak.py` | 20 路并发，锁、连接、内存有没有泄漏 |
| `scripts/check_shutdown.py` | 停机时在途对话有没有落库 |
| `gate/` | 换框架版本后的回归 |

前端联调：`AGENT_PROXY_TARGET=http://localhost:9091 npm run dev`，对话走 Python，其余走 Java。

测试机地址（`RAGENT_TEST_HOST`）和模型 key（`BAILIAN_API_KEY`）放在仓库外的
`/root/.config/ragent-agent-py/env`，不要提交。

## 契约和基线

- `docs/contract.md`：前端依赖的接口行为。
- `tests/fixtures/java/`：Java 版录下的真实行为，Python 按它验收。
- `tests/fixtures/*.dump`：测试库快照，`infra.sh restore` 还原。

重新录制（Java 的行为变了才需要）：

```bash
scripts/remote.sh run bash -c 'scripts/infra.sh build && scripts/infra.sh up && scripts/infra.sh restore \
  && scripts/infra.sh model --record && scripts/infra.sh mcp && scripts/infra.sh java \
  && uv run python -m scripts.record_java .work/java'
scripts/remote.sh pull .work/java/ tests/fixtures/java/
scripts/remote.sh pull tests/fixtures/model_cache.jsonl tests/fixtures/
```
