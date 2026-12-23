"""装配 Agent。对应 Java 的 ReActAgentProvider。

构造很轻，每次运行现做一个，人设、工具、技能的改动下一轮就生效，不用维护缓存。
"""

import asyncio
from dataclasses import dataclass
from typing import Any

from psycopg_pool import AsyncConnectionPool
from pydantic_ai import Agent
from pydantic_ai.capabilities import Instrumentation
from pydantic_ai.models import Model
from pydantic_ai.tools import DeferredToolRequests

from ragent_agent.agent.business import BusinessTools
from ragent_agent.agent.completeness import RequireCompleteReply
from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.hooks import FitContext, HideLockedTools, IterationLimit, RecallMemory
from ragent_agent.agent.model import chat_settings
from ragent_agent.agent.prompts import KNOWLEDGE_TOOL, MAIN, MEMORY_TOOL, load_prompts
from ragent_agent.agent.skills import Skill, load_skills, with_resident_skills
from ragent_agent.agent.toolbox import Toolbox, ToolboxBuilder
from ragent_agent.config import AgentSettings
from ragent_agent.errors import ServiceError
from ragent_agent.memory.compactor import Compactor
from ragent_agent.memory.limits import MemoryLimits
from ragent_agent.memory.service import MemoryService
from ragent_agent.retrieval.facade import KnowledgeSearch
from ragent_agent.retrieval.repository import KIND_MCP, RetrievalRepository
from ragent_agent.tracing import DISABLED, Tracing


@dataclass(frozen=True)
class ActiveAgent:
    agent: Agent[RunDeps, str | DeferredToolRequests]
    toolbox: Toolbox
    # 常驻模式下为空，没有需要解锁的工具
    skills: list[Skill]
    # 正常步数加一次总结。总结那次没给工具，模型还要调就到此为止
    request_limit: int


class AgentFactory:
    def __init__(self, *, pool: AsyncConnectionPool, model: Model, settings: AgentSettings,
                 search: KnowledgeSearch, repository: RetrievalRepository, tools: BusinessTools,
                 memory: MemoryService, compactor: Compactor, tracing: Tracing = DISABLED):
        self._pool = pool
        self._model = model
        self._settings = settings
        self._search = search
        self._repository = repository
        self._memory = memory
        # 放最外层，模型和工具的耗时才包含其他钩子
        self._tracing = [Instrumentation(tracing.instrumentation)] if tracing.instrumentation else []
        self._compactor = compactor
        self._limits = MemoryLimits.of(settings.memory)
        self.tools = tools

    async def create(self) -> ActiveAgent:
        prompts, skills, (nodes, _), available = await asyncio.gather(
            load_prompts(self._pool),
            load_skills(self._pool),
            self._repository.intent_leaves(KIND_MCP),
            self.tools.discover(),
        )
        persona = _required(prompts, MAIN)
        if self._settings.skill.resident:
            persona, skills = with_resident_skills(persona, skills), []

        builder = ToolboxBuilder()
        builder.add_search(self._search, _required(prompts, KNOWLEDGE_TOOL))
        if self._memory.enabled and prompts.get(MEMORY_TOOL):
            builder.add_memory(self._memory, prompts[MEMORY_TOOL])
        if skills:
            builder.add_skills(skills)
        builder.add_business([n for n in nodes if n.mcp_tool_id], available)
        toolbox = builder.build()

        agent: Agent[Any, Any] = Agent(
            self._model,
            deps_type=RunDeps,
            instructions=persona,
            output_type=[str, DeferredToolRequests],
            toolsets=[toolbox.toolset],
            model_settings=chat_settings(self._settings),
            capabilities=[
                *self._tracing,
                FitContext(self._compactor, self._limits),
                RecallMemory(self._memory),
                HideLockedTools(skills),
                IterationLimit(self._settings.max_iters),
                RequireCompleteReply(),
            ],
            # 工具报错要让模型自己换办法，次数由迭代上限兜底，不能因为重试次数用完就中断整轮
            retries={"tools": self._settings.max_iters, "output": 0},
        )
        return ActiveAgent(agent, toolbox, skills, self._settings.max_iters + 1)

    async def has_business_tools(self) -> bool:
        (nodes, _), available = await asyncio.gather(self._repository.intent_leaves(KIND_MCP), self.tools.discover())
        return any(node.mcp_tool_id in available for node in nodes)


def _required(prompts: dict[str, str], slot: str) -> str:
    if not prompts.get(slot):
        raise ServiceError(f"提示词 {slot} 不能为空")
    return prompts[slot]
