"""装配 Agent。对应 Java 的 ReActAgentProvider。

构造很轻，每次运行现做一个，人设和工具的改动下一轮就生效，不用维护缓存。
"""

from dataclasses import dataclass
from typing import Any

from psycopg_pool import AsyncConnectionPool
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.tools import DeferredToolRequests

from ragent_agent.agent.completeness import RequireCompleteReply
from ragent_agent.agent.prompts import MAIN, load_prompts
from ragent_agent.agent.toolbox import Toolbox
from ragent_agent.chat.facts import RunFacts
from ragent_agent.errors import ServiceError


@dataclass
class RunDeps:
    """工具和钩子在运行中能拿到的上下文。"""

    user_id: str
    conversation_id: str
    question_message_id: str
    facts: RunFacts


@dataclass(frozen=True)
class ActiveAgent:
    agent: Agent[RunDeps, str | DeferredToolRequests]
    toolbox: Toolbox


class AgentFactory:
    def __init__(self, pool: AsyncConnectionPool, model: Model, max_iters: int):
        self._pool = pool
        self._model = model
        self._max_iters = max_iters

    async def create(self) -> ActiveAgent:
        prompts = await load_prompts(self._pool)
        persona = prompts.get(MAIN)
        if not persona:
            raise ServiceError("Agent人设内容不允许为空")
        toolbox = Toolbox()
        agent: Agent[Any, Any] = Agent(
            self._model,
            deps_type=RunDeps,
            instructions=persona,
            output_type=[str, DeferredToolRequests],
            toolsets=toolbox.toolsets,
            capabilities=[RequireCompleteReply()],
            # 工具报错要让模型自己换办法，次数由迭代上限兜底，不能因为重试次数用完就中断整轮
            retries={"tools": self._max_iters, "output": 0},
        )
        return ActiveAgent(agent, toolbox)
