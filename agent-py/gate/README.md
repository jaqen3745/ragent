# 第 0 步：验证关卡

升级 Pydantic AI、Sa-Token 或 MCP SDK 后也用它回归。都在测试机上跑（`scripts/remote.sh run ...`），下面是测试机上的命令。

```bash
scripts/infra.sh up

# 登录态和雪花 ID：用 Java 端真实的 Sa-Token 和 Hutool 写入，再用 Python 读
(cd .. && bash mvnw -q -pl framework dependency:build-classpath -Dmdep.outputFile=$PWD/agent-py/.work/cp.txt)
uv run python gate/check_login_and_ids.py .work/cp.txt

# Java MCP：需要业务种子数据
scripts/infra.sh mcp-build && scripts/infra.sh mcp-up
podman exec -i ragent-py-pg bash -s bit < ../resources/database/seed/ragent-seed.sh
uv run python gate/check_mcp.py

# 审批恢复、停止、混合批次
uv run python gate/check_model.py --stub                 # 假模型
uv run python gate/check_model.py                        # agent.chat 配置的模型
uv run python gate/check_model.py deepseek-v4.1-flash    # 同一供应商换个模型
```
