"""工具执行前的关卡：写操作审批、技能锁、执行时刻。

审批照 Java 整批暂停：同一批里只要有一个调用要用户确认，其余的也不执行，等结论出来一起跑。
Pydantic AI 默认会先执行不需要确认的，所以在工具集外面包一层，把同批的其余调用也挡下来。
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.exceptions import ApprovalRequired, ToolFailed
from pydantic_ai.messages import ModelResponse
from pydantic_ai.tools import DeferredToolRequests, DeferredToolResults, ToolDenied
from pydantic_ai.toolsets import ToolsetTool, WrapperToolset

from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.skills import LOCKED_MESSAGE

DENIAL_EXPLANATION = (
    "用户在确认卡片上点了取消，这次操作没有执行。这不是权限不足，也不是系统故障。\n"
    "请如实告诉用户操作已取消；等用户确认后再重新发起。"
)
_NEEDS_USER = "needs_user"


@dataclass
class GuardedToolset(WrapperToolset[RunDeps]):
    needs_confirm: Callable[[str], bool]

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[RunDeps], tool: ToolsetTool[RunDeps]
    ) -> Any:
        locked, facts = ctx.deps.locked, ctx.deps.facts
        if not ctx.tool_call_approved:
            asking = asks_user([name], self.needs_confirm, locked)
            if asking or asks_user(_batch_tool_names(ctx), self.needs_confirm, locked):
                raise ApprovalRequired(metadata={_NEEDS_USER: asking})
        if name in locked:
            raise ToolFailed(LOCKED_MESSAGE)
        call_id = ctx.tool_call_id or ""
        facts.mark_started(call_id)
        try:
            return await super().call_tool(name, tool_args, ctx, tool)
        finally:
            facts.mark_ended(call_id)


def asks_user(names: list[str], needs_confirm: Callable[[str], bool], locked: frozenset[str]) -> bool:
    """这些调用里有没有要用户确认的。没解锁的工具不会真的执行，不用问。"""
    return any(needs_confirm(name) and name not in locked for name in names)


def _batch_tool_names(ctx: RunContext[Any]) -> list[str]:
    for message in reversed(ctx.messages):
        if isinstance(message, ModelResponse):
            return [call.tool_name for call in message.tool_calls]
    return []


def pending_of(requests: DeferredToolRequests) -> dict[str, bool]:
    return {
        call.tool_call_id: requests.metadata.get(call.tool_call_id, {}).get(_NEEDS_USER, True)
        for call in requests.approvals
    }


def settle(pending: dict[str, bool], approved: bool) -> DeferredToolResults:
    """用户只裁决卡片上的调用，随批暂停的一律放行。"""
    return DeferredToolResults(
        approvals={
            call_id: ToolDenied(DENIAL_EXPLANATION) if needs_user and not approved else True
            for call_id, needs_user in pending.items()
        }
    )
