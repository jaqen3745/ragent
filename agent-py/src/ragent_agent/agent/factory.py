"""装配 Agent。

构造很轻，每次运行现做一个，人设、工具、技能的改动下一轮就生效，不用维护缓存。
"""

import asyncio
import hashlib
from dataclasses import dataclass
from typing import Any

from psycopg_pool import AsyncConnectionPool
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.capabilities import Instrumentation
from pydantic_ai.models import Model
from pydantic_ai.tools import DeferredToolRequests

from ragent_agent.agent.business import BusinessTools
from ragent_agent.agent.completeness import RequireCompleteReply
from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.hooks import FitContext, HideLockedTools, IterationLimit, RecallMemory, SaveProgress
from ragent_agent.agent.model import chat_settings
from ragent_agent.agent.prompts import KNOWLEDGE_TOOL, MAIN, MEMORY_TOOL, load_prompts
from ragent_agent.agent.skills import Skill, load_skills, with_resident_skills
from ragent_agent.agent.toolbox import Toolbox, ToolboxBuilder
from ragent_agent.config import AgentSettings
from ragent_agent.errors import ServiceError
from ragent_agent.knowledge.space import KnowledgeSpace
from ragent_agent.llm.text import load_prompt
from ragent_agent.memory.compactor import Compactor
from ragent_agent.memory.limits import MemoryLimits
from ragent_agent.memory.service import MemoryService
from ragent_agent.retrieval.repository import KIND_MCP, RetrievalRepository
from ragent_agent.task.hooks import KeepTaskInMind
from ragent_agent.task.run import TaskRun
from ragent_agent.task.state import Workspace
from ragent_agent.task.tools import TaskTools
from ragent_agent.task.verify import Verifier
from ragent_agent.tracing import DISABLED, Tracing

# 任务自主时，本轮最近几次工具往返的原文不清理。更早的靠工作记忆里的结论和编号
_KEEP_IN_TURN = 4
# 回答被退回最多几次。任务自己退回到一定次数就会放行，这里只要不比它少
_OUTPUT_RETRIES = 5


@dataclass(frozen=True)
class ActiveAgent:
    agent: Agent[RunDeps, str | DeferredToolRequests]
    toolbox: Toolbox
    # 常驻模式下为空，没有需要解锁的工具
    skills: list[Skill]
    # 正常步数加一次总结。总结那次没给工具，模型还要调就到此为止
    request_limit: int
    # 有没有任务自主
    autonomous: bool
    model: str
    # 提示词和工具的指纹。两次结果不一样时，先看条件是不是变过
    fingerprint: str


class AgentFactory:
    def __init__(self, *, pool: AsyncConnectionPool, model: Model, settings: AgentSettings,
                 space: KnowledgeSpace, repository: RetrievalRepository, tools: BusinessTools,
                 memory: MemoryService, compactor: Compactor, task_tools: TaskTools, verifier: Verifier,
                 tracing: Tracing = DISABLED):
        self._pool = pool
        self.model = model
        self._settings = settings
        self._space = space
        self._repository = repository
        self._memory = memory
        self._tracing = tracing
        self._compactor = compactor
        self._limits = MemoryLimits.of(settings.memory)
        self._task_tools = task_tools
        self._verifier = verifier if settings.task.verify_claims else None
        self.tools = tools

    def open_task(self, workspace: Workspace) -> TaskRun:
        """工作台里已经有任务才能调用。"""
        return TaskRun(workspace, self._settings.task, self._verifier, max_steps=self._settings.max_iters,
                       timeout_seconds=self._settings.sse_timeout_ms / 1000)

    async def create(self, *, autonomous: bool | None = None, knowledge_only: bool = False,
                     recording: bool = False) -> ActiveAgent:
        """autonomous 不传就按配置。knowledge_only 只带知识库工具，评测用，免得碰到业务数据和用户记忆。

        recording 表示这次运行是 trace 模式。
        """
        autonomous = self._settings.task.enabled if autonomous is None else autonomous
        prompts, skills, nodes, available = await asyncio.gather(
            load_prompts(self._pool),
            load_skills(self._pool),
            self._repository.intent_leaves(KIND_MCP),
            self.tools.discover(),
        )
        persona = _required(prompts, MAIN)
        if knowledge_only:
            skills, nodes = [], []
        if self._settings.skill.resident:
            persona, skills = with_resident_skills(persona, skills), []

        if autonomous:
            # 做法写在代码里而不是人设里：它和工具是配套的，换了人设也要能用
            persona = f"{persona}\n\n{load_prompt('task-autonomy')}"

        builder = ToolboxBuilder()
        if autonomous:
            builder.add_task(self._task_tools.build(_required(prompts, KNOWLEDGE_TOOL)))
        else:
            builder.add_search(self._space, _required(prompts, KNOWLEDGE_TOOL))
        if self._memory.enabled and not knowledge_only and prompts.get(MEMORY_TOOL):
            builder.add_memory(self._memory, prompts[MEMORY_TOOL])
        if skills:
            builder.add_skills(skills)
        builder.add_business([n for n in nodes if n.mcp_tool_id], available)
        toolbox = builder.build()
        instrumentation = self._tracing.instrument(recording)

        agent: Agent[Any, Any] = Agent(
            self.model,
            deps_type=RunDeps,
            instructions=persona,
            output_type=[str, DeferredToolRequests],
            toolsets=[toolbox.toolset],
            model_settings=chat_settings(self._settings),
            capabilities=[
                # 放最外层，模型和工具的耗时才包含其他钩子
                *([Instrumentation(instrumentation)] if instrumentation else []),
                FitContext(self._compactor, self._limits, _KEEP_IN_TURN if autonomous else None),
                RecallMemory(self._memory),
                HideLockedTools(skills),
                # 要在步数检查之前，那里要用最新的步数，收尾的提示也得排在它后面
                KeepTaskInMind(),
                IterationLimit(self._settings.max_iters),
                SaveProgress(),
                RequireCompleteReply(),
            ],
            # 工具报错要让模型自己换办法，次数由迭代上限兜底，不能因为重试次数用完就中断整轮
            retries={"tools": self._settings.max_iters, "output": _OUTPUT_RETRIES},
        )
        agent.output_validator(_check_before_answering)
        fingerprint = hashlib.sha256((persona + toolbox.manifest).encode()).hexdigest()[:8]
        return ActiveAgent(agent, toolbox, skills, self._settings.max_iters + 1, autonomous, self._settings.chat.model,
                           fingerprint)


async def _check_before_answering(ctx: RunContext[RunDeps], output: Any) -> Any:
    """列过计划的，回答先核对再给用户看。没通过就接着做，那段回答用户没有看到。"""
    task = ctx.deps.task
    if task is None or isinstance(output, DeferredToolRequests):
        return output
    if problems := await task.before_answer(output):
        raise ModelRetry("系统核对后发现这段回答还有问题：\n- " + "\n- ".join(problems)
                         + "\n处理完重新写一份完整的回答。用户没有看到这一份，所以新的回答里不要提到它，也不要提到核对、反馈和修改。")
    return output


def _required(prompts: dict[str, str], slot: str) -> str:
    if not prompts.get(slot):
        raise ServiceError(f"提示词 {slot} 不能为空")
    return prompts[slot]
