"""每次请求模型前后的处理。"""

import dataclasses
import logging
from dataclasses import dataclass
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestContext

from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.skills import Skill, locked_tools
from ragent_agent.memory.compactor import Compactor
from ragent_agent.memory.edit import render_memories
from ragent_agent.memory.history import asks_something, count_chars, fold_steps, trim_tool_results
from ragent_agent.memory.limits import MemoryLimits
from ragent_agent.memory.service import MemoryService
from ragent_agent.task.run import STOP_REASONS
from ragent_agent.task.tools import COGNITION
from ragent_agent.tracing import FINAL_ANSWER, mark_purpose

log = logging.getLogger(__name__)

_SUMMARIZE = (
    "{reason}，不能再调用工具。请直接根据目前的结果回答用户：先给出已经查到或办好的，"
    "再说明还有什么没有完成。"
)
_SUMMARIZE_TASK = (
    "只写任务进展里站得住的结论，后面标来源编号；推断、矛盾和没有找到的部分如实说明，不要补上没有依据的内容。"
)
_SUMMARIZE_UNNOTED = "任务进展里还没有记过结论：按上面实际看到的内容回答，资料里的事实后面标来源编号，没查清的如实说明。"
_LIMIT_HINT = "已达到最大迭代次数，正在生成当前执行结果的总结"


@dataclass
class FitContext(AbstractCapability[RunDeps]):
    """上下文太长时先压缩成摘要，压不了或还没到那么长就裁剪旧的检索结果。改的是会话历史本身。"""

    compactor: Compactor
    limits: MemoryLimits
    # 本轮最近几次工具往返不裁剪，None 表示本轮的都不动
    keep_in_turn: int | None = None

    async def process_history(self, ctx: RunContext[RunDeps], messages: list[ModelMessage]) -> list[ModelMessage]:
        size = count_chars(messages)
        if size <= self.limits.trim_above:
            return messages
        try:
            # 只在新一轮开始时压缩，工具往返进行到一半不动
            if self.limits.summary_enabled and size > self.limits.compact_above and asks_something(messages[-1]):
                compacted = await self.compactor.compact(messages, ctx.deps.user_id, ctx.deps.conversation_id)
                if compacted is not None:
                    return compacted
            trimmed = trim_tool_results(messages, self.limits.evictable, self.keep_in_turn)
            task = ctx.deps.task
            if task is None or self.keep_in_turn is None or count_chars(trimmed) <= self.limits.compact_above:
                return trimmed
            # 一轮走了很多步，光清检索结果不够。要点在工作记忆里，早的步骤整段收起来
            shorter, folded = fold_steps(trimmed, self.limits.evictable | COGNITION, self.keep_in_turn)
            task.folded += folded
            log.info("本轮太长，收起较早的 %d 步, conversationId: %s", folded, ctx.deps.conversation_id)
            return shorter
        except Exception:
            log.exception("上下文整理失败，本次按原样发送, conversationId: %s", ctx.deps.conversation_id)
            return messages


class SaveProgress(AbstractCapability[RunDeps]):
    """每次请求模型前存一次进度。进程中途没了，用户说“继续”还能接着做。"""

    async def before_model_request(
        self, ctx: RunContext[RunDeps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if ctx.deps.checkpoint is not None:
            await ctx.deps.checkpoint(ctx.messages)
        return request_context


@dataclass
class RecallMemory(AbstractCapability[RunDeps]):
    """把长期记忆放在人设之后、会话之前。只影响这一次请求，不进会话历史。"""

    memory: MemoryService

    async def before_model_request(
        self, ctx: RunContext[RunDeps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if ctx.deps.memories is None:
            ctx.deps.memories = await self.memory.recall(ctx.deps.user_id)
        if not ctx.deps.memories:
            return request_context
        block = ModelRequest([UserPromptPart(render_memories(ctx.deps.memories))])
        return dataclasses.replace(request_context, messages=[block, *request_context.messages])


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
    """到了上限后再给一次机会，不带工具，让模型总结收尾。任务自主时除了步数，还看时限、用量和停滞。"""

    max_iters: int

    async def before_model_request(
        self, ctx: RunContext[RunDeps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if (task := ctx.deps.task) is not None:
            reason = task.stop_reason()
            hint = f"{STOP_REASONS[reason]}，正在根据已有的依据写回答" if reason else None
        else:
            hint = _LIMIT_HINT if ctx.run_step > self.max_iters else None
        if hint is None:
            return request_context
        mark_purpose(FINAL_ANSWER)
        ctx.deps.notify("hint", {"code": "MAX_ITERATIONS", "text": hint})
        prompt = _SUMMARIZE.format(reason=STOP_REASONS[reason if task is not None else "steps"])
        if task is not None:
            prompt += _SUMMARIZE_TASK if task.state.claims else _SUMMARIZE_UNNOTED
        final = _without_tools(request_context, None)
        # 换成新列表，只影响这一次请求，不进会话历史
        return dataclasses.replace(final, messages=[*final.messages, ModelRequest([UserPromptPart(prompt)])])


def _without_tools(context: ModelRequestContext, names: frozenset[str] | None) -> Any:
    """names 为 None 表示全部去掉。"""
    parameters = context.model_request_parameters
    kept = [tool for tool in parameters.function_tools if names is not None and tool.name not in names]
    return dataclasses.replace(
        context, model_request_parameters=dataclasses.replace(parameters, function_tools=kept)
    )
