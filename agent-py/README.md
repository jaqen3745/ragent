# ragent-agent

Ragent Agent 对话链路的 Python 实现，替换 Java 的 `agent` 模块。入库、控制台、看板和 `mcp-server` 仍在 Java。

配置直接读 `bootstrap/src/main/resources/application.yaml`，覆盖规则和 Spring 一致。

```bash
uv sync
uv run pytest                        # 单测，本机就能跑

# 要数据库、Java 或真实模型的，放到测试机上跑
scripts/remote.sh setup              # 首次准备
scripts/remote.sh run scripts/infra.sh up
scripts/remote.sh run uv run python gate/check_model.py
```

测试机地址（`RAGENT_TEST_HOST`）和模型 key（`BAILIAN_API_KEY`）放在仓库外的
`/root/.config/ragent-agent-py/env`，不要提交。
