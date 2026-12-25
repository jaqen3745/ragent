"""把工作记忆放到模型眼前。"""

import dataclasses
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestContext

from ragent_agent.agent.deps import RunDeps
from ragent_agent.task.render import render_task


class KeepTaskInMind(AbstractCapability[RunDeps]):
    """每次请求前更新步数，把最新的任务进展接在最后。只影响这一次请求，不进会话历史。

    放在最后而不是开头：前面的内容不变，供应商的前缀缓存才能命中，长任务里目标也不会离得太远。
    """

    async def before_model_request(
        self, ctx: RunContext[RunDeps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        run = ctx.deps.task
        if run is None:
            return request_context
        run.enter_step(ctx.run_step, _tokens(ctx.usage))
        space = run.workspace
        if not (run.state.moves or run.state.structured or space.previous or space.unfinished or space.constraints):
            # 会话刚开始，要说的都在用户的提问里
            return request_context
        block = ModelRequest([UserPromptPart(render_task(run))])
        return dataclasses.replace(request_context, messages=[*request_context.messages, block])


def _tokens(usage: Any) -> int:
    return usage.total_tokens or 0
