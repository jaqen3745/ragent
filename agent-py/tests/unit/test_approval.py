from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.tools import DeferredToolRequests
from pydantic_ai.toolsets import FunctionToolset

from ragent_agent.agent.approval import DENIAL_EXPLANATION, GuardedToolset, pending_of, settle
from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.skills import LOCKED_MESSAGE
from ragent_agent.chat.facts import RunFacts


def build(calls: list[str], ran: list[str]) -> Agent:
    def model(messages, _):
        if any(p.part_kind == "tool-return" for p in messages[-1].parts):
            return ModelResponse(parts=[TextPart("完成")])
        return ModelResponse(parts=[ToolCallPart(n, {}, tool_call_id=f"{n}-{i}") for i, n in enumerate(calls)])

    tools = FunctionToolset()
    for name in ("read", "write"):
        tools.add_function(lambda name=name: ran.append(name) or name, name=name)
    gate = GuardedToolset(tools, needs_confirm=lambda name: name == "write")
    return Agent(FunctionModel(model), deps_type=RunDeps, output_type=[str, DeferredToolRequests], toolsets=[gate])


def deps(locked: frozenset[str] = frozenset()) -> RunDeps:
    return RunDeps("u", "c", "m", RunFacts("t"), lambda *_: None, locked)


async def test_read_only_batch_runs_directly():
    ran = []
    result = await build(["read", "read"], ran).run("x", deps=deps())
    assert (result.output, ran) == ("完成", ["read", "read"])


async def test_one_write_holds_the_whole_batch():
    ran = []
    agent = build(["read", "write"], ran)
    first = await agent.run("x", deps=deps())
    assert ran == []
    pending = pending_of(first.output)
    assert pending == {"read-0": False, "write-1": True}

    denied = await agent.run(
        message_history=first.all_messages(), deferred_tool_results=settle(pending, approved=False), deps=deps()
    )
    assert ran == ["read"]
    returns = {p.tool_name: p for m in denied.all_messages() for p in m.parts if p.part_kind == "tool-return"}
    assert (returns["read"].outcome, returns["write"].outcome) == ("success", "denied")
    assert returns["write"].content == DENIAL_EXPLANATION


async def test_locked_tool_fails_without_asking_the_user():
    ran, context = [], deps(frozenset({"write"}))
    result = await build(["read", "write"], ran).run("x", deps=context)
    assert ran == ["read"]
    returns = {p.tool_name: p for m in result.all_messages() for p in m.parts if p.part_kind == "tool-return"}
    assert (returns["write"].outcome, returns["write"].content) == ("failed", LOCKED_MESSAGE)
    # 没真正执行的调用没有起止时刻
    assert context.facts.tool("write-1").started_at is None
    assert context.facts.tool("read-0").ended_at is not None
