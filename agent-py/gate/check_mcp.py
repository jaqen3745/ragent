"""第 0 步：Python 调 Java mcp-server，身份走 _meta。

用法：scripts/infra.sh mcp-up && uv run python gate/check_mcp.py
"""

import asyncio
import json
import sys
from dataclasses import dataclass

from pydantic_ai import Agent, RunContext
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

import ragent_agent  # noqa: F401  关掉框架横幅

URL = "http://127.0.0.1:9099/mcp"
META_USER_ID = "com.nageoffer.ragent/userId"
ADMIN = "2001523723396308993"
OWN_ORDER = "1990000000000000103"
failures = []


@dataclass
class Deps:
    user_id: str | None


def check(name, ok, detail=""):
    print(("通过" if ok else "失败"), name, detail)
    if not ok:
        failures.append(name)


async def with_identity(ctx: RunContext[Deps], call_tool, name, args):
    metadata = {META_USER_ID: ctx.deps.user_id} if ctx.deps.user_id else None
    return await call_tool(name, args, metadata=metadata)


async def call(toolset, user_id, name, args):
    """让假模型调一次工具，返回 (结果文本, 状态, 发给模型的工具定义)。"""
    seen = {}

    async def model(messages, info: AgentInfo):
        seen["tools"] = info.function_tools
        for part in messages[-1].parts:
            if part.part_kind in ("tool-return", "retry-prompt"):
                seen["part"] = part
                return ModelResponse(parts=[TextPart("ok")])
        return ModelResponse(parts=[ToolCallPart(name, args, tool_call_id="c1")])

    agent = Agent(FunctionModel(model), deps_type=Deps, toolsets=[toolset])
    await agent.run("x", deps=Deps(user_id))
    part = seen["part"]
    text = part.content if isinstance(part.content, str) else json.dumps(part.content, ensure_ascii=False)
    return text, getattr(part, "outcome", part.part_kind), seen["tools"]


async def main():
    toolset = MCPToolset(URL, process_tool_call=with_identity, tool_error_behavior="failed")
    async with toolset:
        tools = {t.name: t for t in await toolset.client.list_tools()}
        check("列出工具", {"query_order", "create_order", "current_date"} <= tools.keys(), f"共 {len(tools)} 个")
        hints = {n: (t.annotations.model_dump(by_alias=True) if t.annotations else {}).get("readOnlyHint")
                 for n, t in tools.items()}
        check("只读声明能读到", hints["query_order"] is True and hints["create_order"] is False)
        writes = sorted(n for n, h in hints.items() if h is not True)
        print("     需要审批的写操作：", ", ".join(writes))

        text, outcome, defs = await call(toolset, ADMIN, "query_order", {})
        check("带身份查到本人订单", OWN_ORDER in text and outcome == "success", f"{len(text)} 字")
        query_def = next(d for d in defs if d.name == "query_order")
        check("身份不在模型可见的参数里", "userId" not in json.dumps(query_def.parameters_json_schema))

        text, outcome, _ = await call(toolset, ADMIN, "query_order", {"orderNo": OWN_ORDER})
        check("查单笔详情", OWN_ORDER in text and "已发货" in text)
        text, outcome, _ = await call(toolset, None, "query_order", {})
        check("不带身份被拒", "无法确认你的身份" in text and outcome != "success", f"状态 {outcome}")
        # mcp-server 有意让“不是你的”和“不存在”返回一样，避免被用来探测别人的单号
        others, others_outcome, _ = await call(toolset, "1", "query_order", {"orderNo": OWN_ORDER})
        missing, missing_outcome, _ = await call(toolset, ADMIN, "query_order", {"orderNo": "42"})
        check("别人看不到这笔订单", (others.replace(OWN_ORDER, "42"), others_outcome) == (missing, missing_outcome),
              others[:40])
        text, outcome, _ = await call(toolset, ADMIN, "search_product", {"keyword": "iPhone"})
        check("中文结果正常", "iPhone" in text, text[:30].replace("\n", " "))

        # 同一个长连接上不同用户并发，身份不能串
        users = [ADMIN, "1"] * 10
        results = await asyncio.gather(*(call(toolset, u, "query_order", {}) for u in users))
        check("并发 20 次身份不串", all((OWN_ORDER in r[0]) == (u == ADMIN) for u, r in zip(users, results)))
    sys.exit(f"未通过: {failures}" if failures else 0)


asyncio.run(main())
