"""每次请求模型前后的处理。"""

import dataclasses
from dataclasses import dataclass
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestContext

from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.skills import Skill, locked_tools

_SUMMARIZE = (
    "已经达到最大处理步数，不能再调用工具。请直接根据目前的结果回答用户：先给出已经查到或办好的，"
    "再说明还有什么没有完成。"
)
_LIMIT_HINT = "已达到最大迭代次数，正在生成当前执行结果的总结"


@dataclass
class HideLockedTools(AbstractCapability[RunDeps]):
    """没解锁的工具只从发给模型的清单里去掉。执行层仍然认得它，模型硬调时能得到“尚未解锁”的提示。

    必须用 prepare_model_request。放在 before_model_request 里，框架会认为工具清单变了，
    往会话历史里写一条“以下工具现在可用”，还会改写系统提示词。
    """

    skills: list[Skill]

    async def prepare_model_request(
        self, ctx: RunContext[RunDeps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        ctx.deps.locked = locked_tools(self.skills, ctx.messages)
        return _without_tools(request_context, ctx.deps.locked) if ctx.deps.locked else request_context


@dataclass
class IterationLimit(AbstractCapability[RunDeps]):
    """步数用完后再给一次机会，不带工具，让模型总结收尾。"""

    max_iters: int

    async def before_model_request(
        self, ctx: RunContext[RunDeps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if ctx.run_step <= self.max_iters:
            return request_context
        ctx.deps.notify("hint", {"code": "MAX_ITERATIONS", "text": _LIMIT_HINT})
        final = _without_tools(request_context, None)
        # 换成新列表，只影响这一次请求，不进会话历史
        return dataclasses.replace(final, messages=[*final.messages, ModelRequest([UserPromptPart(_SUMMARIZE)])])


def _without_tools(context: ModelRequestContext, names: frozenset[str] | None) -> Any:
    """names 为 None 表示全部去掉。"""
    parameters = context.model_request_parameters
    kept = [tool for tool in parameters.function_tools if names is not None and tool.name not in names]
    return dataclasses.replace(
        context, model_request_parameters=dataclasses.replace(parameters, function_tools=kept)
    )
