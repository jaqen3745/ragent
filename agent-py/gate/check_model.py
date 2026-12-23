"""第 0 步：审批后换进程恢复、中途停止、混合批次。

每一步是一个独立进程，前后只靠 t_agent_state 传递上下文。

用法（配置和 key 从环境变量来，见 scripts/remote.sh）：
  python gate/check_model.py --stub                   假模型，验证脚本和框架行为
  python gate/check_model.py                          真实调用 agent.chat 配置的模型
  python gate/check_model.py deepseek-v4.1-flash      同一供应商换个模型
"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from psycopg_pool import AsyncConnectionPool
from pydantic_ai import Agent, CancellationToken
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import (
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ThinkingPartDelta,
)
from pydantic_ai.run import AgentRunResultEvent
from pydantic_ai.tools import DeferredToolRequests
from pydantic_ai.toolsets import FunctionToolset

import ragent_agent  # noqa: F401  关掉框架横幅
from ragent_agent.agent.approval import GuardedToolset, pending_of, settle
from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.model import build_chat_model, chat_settings
from ragent_agent.chat.facts import RunFacts
from ragent_agent.chat.state import SessionState, load_state, save_state
from ragent_agent.config import load_settings

USER = "gate-user"
STUB_PORT = 18079
WRITE_TOOLS = {"submit_ticket"}
INSTRUCTIONS = (
    "你是客服助手，用中文简短回答。查订单用 query_order，提交工单用 submit_ticket，导出报表用 slow_export。"
    "用户要求同时做几件事时，必须在同一次回复里一起发起全部工具调用。工单直接提交，系统会让用户确认，不要自己再问。"
)


# ---------------------------------------------------------------- 单步进程
def log_run(tool: str) -> None:
    with open(os.environ["GATE_LOG"], "a", encoding="utf-8") as f:
        f.write(tool + "\n")


def build_agent() -> Agent:
    tools = FunctionToolset()

    @tools.tool_plain
    async def query_order(order_no: str) -> str:
        """查询订单状态。"""
        log_run("query_order")
        return f"订单 {order_no} 已发货，预计明天送达。"

    @tools.tool_plain
    async def submit_ticket(title: str) -> str:
        """提交一张工单。"""
        log_run("submit_ticket")
        return f"工单已提交，单号 T-1001，标题：{title}"

    @tools.tool_plain
    async def slow_export() -> str:
        """导出报表，比较慢。"""
        log_run("slow_export")
        await asyncio.sleep(20)
        return "导出完成"

    settings = load_settings()
    return Agent(
        build_chat_model(settings),
        model_settings=chat_settings(settings.agent),
        instructions=INSTRUCTIONS,
        output_type=[str, DeferredToolRequests],
        deps_type=RunDeps,
        toolsets=[GuardedToolset(tools, needs_confirm=WRITE_TOOLS.__contains__)],
    )


async def step(action: str, session: str, text: str) -> dict:
    """action: ask / approve / deny / stop-text / stop-thinking / stop-tool"""
    async with AsyncConnectionPool(kwargs=load_settings().pg_params, min_size=1, max_size=1, open=False) as pool:
        state = await load_state(pool, USER, session)
        if action in ("approve", "deny"):
            if not state.pending:
                return {"expired": True}
            args = {"deferred_tool_results": settle(state.pending, action == "approve")}
        else:
            args = {"user_prompt": text}
        token = CancellationToken()
        seen = {"text": "", "thinking": ""}
        out: dict = {"action": action}

        async def stop_when_tool_runs():
            while "slow_export" not in Path(os.environ["GATE_LOG"]).read_text():
                await asyncio.sleep(0.05)
            token.cancel()

        watcher = asyncio.create_task(stop_when_tool_runs()) if action == "stop-tool" else None
        try:
            async with build_agent().run_stream_events(
                message_history=state.messages or None, cancellation_token=token, **args,
                deps=RunDeps(USER, session, "", RunFacts(session), lambda *_: None),
            ) as events:
                async for event in events:
                    if isinstance(event, AgentRunResultEvent):
                        result = event.result
                        continue
                    part = getattr(event, "part", None) if isinstance(event, PartStartEvent) else None
                    delta = event.delta if isinstance(event, PartDeltaEvent) else None
                    if isinstance(part, TextPart):
                        seen["text"] += part.content
                    elif isinstance(delta, TextPartDelta):
                        seen["text"] += delta.content_delta
                    elif isinstance(part, ThinkingPart):
                        seen["thinking"] += part.content
                    elif isinstance(delta, ThinkingPartDelta):
                        seen["thinking"] += delta.content_delta or ""
                    if (action == "stop-text" and len(seen["text"]) > 40) or (
                        action == "stop-thinking" and len(seen["thinking"]) > 1
                    ):
                        token.cancel()
            messages = result.all_messages()
            deferred = isinstance(result.output, DeferredToolRequests)
            pending = pending_of(result.output) if deferred else {}
            out["output"] = None if deferred else result.output
        except RunCancelled as cancelled:
            messages, pending = cancelled.all_messages(), {}
            out["cancelled"] = True
        finally:
            if watcher:
                watcher.cancel()
        await save_state(pool, USER, session, SessionState(messages, pending))
        last = next(m for m in reversed(messages) if isinstance(m, ModelResponse))
        names = {c.tool_call_id: c.tool_name for c in last.tool_calls}
        return out | {
            "seen": seen,
            "saved_text": last.text or "",
            "saved_thinking": last.thinking or "",
            "pending": {names[i]: needs_user for i, needs_user in pending.items()},
            "outcomes": [
                (p.tool_name, p.outcome) for m in messages for p in m.parts if p.part_kind == "tool-return"
            ],
        }


# ---------------------------------------------------------------- 编排
class Driver:
    def __init__(self, env: dict[str, str], stub: bool):
        self.env, self.stub = env, stub
        self.failures: list[str] = []
        self.run_id = uuid.uuid4().hex[:12]

    def check(self, name, ok, detail=""):
        print("  通过" if ok else "  失败", name, str(detail)[:160].replace("\n", " "), flush=True)
        if not ok:
            self.failures.append(name)

    async def scenario(self, name, body):
        """每个场景独立会话、独立工具日志，可以并行跑。"""
        with tempfile.NamedTemporaryFile("w", suffix=".log") as log:
            env = self.env | {"GATE_LOG": log.name}
            session = f"{self.run_id}-{name}"[:64]

            async def run(action, text=""):
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, __file__, "step", action, session, text,
                    env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await asyncio.wait_for(proc.communicate(), 240)
                if proc.returncode:
                    return {"error": stderr.decode()[-600:]}
                return json.loads(stdout.decode().splitlines()[-1])

            lines: list[tuple] = []
            await body(run, lambda *a: lines.append(a), lambda: Path(log.name).read_text().split())
            print(f"[{name}]")
            for line in lines:
                self.check(*line)

    async def approve(self, run, check, ran):
        r = await run("ask", "帮我提交一张工单，标题是电脑蓝屏")
        check("提问后暂停等确认", r.get("pending") == {"submit_ticket": True} and not ran(), r.get("error", r))
        r = await run("approve")
        check("换进程同意后执行", ran() == ["submit_ticket"] and bool(r.get("output")), r.get("error", r.get("output")))
        r = await run("approve")
        check("重复同意不再执行", r.get("expired") is True and ran() == ["submit_ticket"], r.get("error", ""))
        r = await run("ask", "刚才的工单单号是多少？")
        check("之后能接着问", bool(r.get("output")), r.get("error", r.get("output")))
        check("记得工具结果", self.stub or "1001" in r.get("output", ""))

    async def deny(self, run, check, ran):
        r = await run("ask", "帮我提交一张工单，标题是电脑蓝屏")
        check("提问后暂停等确认", r.get("pending") == {"submit_ticket": True} and not ran(), r.get("error", r))
        r = await run("deny")
        check("拒绝后工具没执行", not ran() and ["submit_ticket", "denied"] in r.get("outcomes", []), r.get("error", ""))
        check("拒绝后有答复", bool(r.get("output")), r.get("error", r.get("output")))
        r = await run("ask", "不用再提交了，谢谢")
        check("之后能接着问", bool(r.get("output")), r.get("error", r.get("output")))

    async def stop_text(self, run, check, ran):
        r = await run("stop-text", "写一篇 500 字的长文，介绍笔记本电脑保养")
        check("输出中停止", r.get("cancelled") is True, r.get("error", ""))
        check("已输出的内容全部保留", r.get("saved_text", "x").startswith(r.get("seen", {}).get("text", "?")),
              f"收到 {len(r.get('seen', {}).get('text', ''))} 字，存下 {len(r.get('saved_text', ''))} 字")
        r = await run("ask", "刚才那篇长文你写到哪了？一句话说")
        check("之后能接着问", bool(r.get("output")), r.get("error", r.get("output")))

    async def stop_thinking(self, run, check, ran):
        r = await run("stop-thinking", "写一篇 500 字的长文，介绍笔记本电脑保养")
        check("思考中停止", r.get("cancelled") is True and not r["seen"]["text"], r.get("error", ""))
        r = await run("ask", "算了，不用写了")
        check("之后能接着问", bool(r.get("output")), r.get("error", r.get("output")))

    async def stop_tool(self, run, check, ran):
        r = await run("stop-tool", "帮我导出报表")
        check("工具执行中停止", r.get("cancelled") is True and ran() == ["slow_export"], r.get("error", ""))
        r = await run("ask", "刚才的导出完成了吗？")
        check("之后能接着问", bool(r.get("output")), r.get("error", r.get("output")))
        check("工具调用有中断结果", ["slow_export", "interrupted"] in r.get("outcomes", []), r.get("outcomes"))

    def mixed(self, approved: bool):
        async def body(run, check, ran):
            r = await run("ask", "同时做两件事：查订单 42 的状态，并提交一张标题为电脑蓝屏的工单")
            both = r.get("pending") == {"query_order": False, "submit_ticket": True}
            check("整批暂停，只有写操作要确认", both and not ran(), r.get("error", r.get("pending")))
            r = await run("approve" if approved else "deny")
            expected = ["query_order", "submit_ticket"] if approved else ["query_order"]
            check("恢复后各执行一次", sorted(ran()) == expected, r.get("error", ran()))
            outcomes = dict(r.get("outcomes", []))
            check("查询不受拒绝影响", outcomes.get("query_order") == "success"
                  and outcomes.get("submit_ticket") == ("success" if approved else "denied"), outcomes)
            check("有答复", bool(r.get("output")), r.get("error", r.get("output")))
        return body

    async def main(self):
        await asyncio.gather(
            self.scenario("同意", self.approve),
            self.scenario("拒绝", self.deny),
            self.scenario("输出中停止", self.stop_text),
            self.scenario("思考中停止", self.stop_thinking),
            self.scenario("工具中停止", self.stop_tool),
            self.scenario("混合批次同意", self.mixed(True)),
            self.scenario("混合批次拒绝", self.mixed(False)),
        )


def main():
    if sys.argv[1:2] == ["step"]:
        print(json.dumps(asyncio.run(step(*sys.argv[2:5])), ensure_ascii=False))
        return
    stub = "--stub" in sys.argv
    env = dict(os.environ)
    server = None
    if stub:
        override = {"agent": {"chat": {"provider": "deepseek", "model": "deepseek-flash", "reasoning-effort": "max"}}}
        env |= {
            "SPRING_APPLICATION_JSON": json.dumps(override),
            "DEEPSEEK_API_KEY": "stub",
            "AI_PROVIDERS_DEEPSEEK_URL": f"http://127.0.0.1:{STUB_PORT}",
        }
        script = Path(__file__).with_name("stub_model.py")
        server = subprocess.Popen([sys.executable, str(script), str(STUB_PORT)])
        time.sleep(1.5)
    elif len(sys.argv) > 1:
        env["RAGENT_ANSWER_MODEL"] = sys.argv[1]
    try:
        driver = Driver(env, stub)
        asyncio.run(driver.main())
    finally:
        if server:
            server.terminate()
    sys.exit(f"未通过: {driver.failures}" if driver.failures else 0)


if __name__ == "__main__":
    main()
