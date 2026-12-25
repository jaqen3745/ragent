"""不带会话地回答一个问题，拿到完整的过程。评测和单独调用知识库问答时用。

三种方式只差自主程度，模型、知识库、步数上限都一样：
- rag：检索一次就回答
- react：普通的工具循环，只有一个检索工具
- task：任务自主
"""

import dataclasses
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from opentelemetry.trace import Span
from pydantic_ai.messages import ModelResponse
from pydantic_ai.usage import UsageLimits

from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.factory import AgentFactory
from ragent_agent.chat.facts import RunFacts
from ragent_agent.ids import Snowflake
from ragent_agent.retrieval.plain_rag import PlainRag
from ragent_agent.task.citations import CitationFilter, render_sources
from ragent_agent.task.ledger import Ledger
from ragent_agent.task.state import Workspace
from ragent_agent.task.store import build_record
from ragent_agent.trace.checks import CITE
from ragent_agent.trace.recorder import RunTrace
from ragent_agent.tracing import DISABLED, Tracing


class Mode(StrEnum):
    RAG = "rag"
    REACT = "react"
    TASK = "task"


@dataclass(frozen=True)
class Exploration:
    mode: Mode
    answer: str
    # 只有任务自主才有
    outcome: str | None = None
    record: dict[str, Any] | None = None
    # 回答里写了但并不存在的来源编号，已经从回答里去掉
    invalid_citations: list[str] = field(default_factory=list)
    documents: list[str] = field(default_factory=list)
    cited_documents: list[str] = field(default_factory=list)
    steps: int = 1
    tokens: int = 0
    duration_ms: int = 0
    # 只有 trace 模式才有
    trace: RunTrace | None = None


class Explorer:
    def __init__(self, factory: AgentFactory, plain: PlainRag, ids: Snowflake, tracing: Tracing = DISABLED):
        self._tracing = tracing
        self._factory = factory
        self._plain = plain
        self._ids = ids

    async def explore(self, question: str, mode: Mode = Mode.TASK, *, recording: bool = False) -> Exploration:
        run_id = self._ids.next_id()
        with self._tracing.run("explore", user_id="", conversation_id="", task_id=run_id, reply_to="",
                               recording=recording) as root:
            found = await self._explore(question, mode, run_id, root, recording)
            self._tracing.content(root, input=question, output=found.answer)
        return dataclasses.replace(found, trace=self._tracing.take(root))

    async def _explore(self, question: str, mode: Mode, run_id: str, root: Span, recording: bool) -> Exploration:
        begin = time.monotonic()

        def elapsed() -> int:
            return int((time.monotonic() - begin) * 1000)

        if mode is Mode.RAG:
            plain = await self._plain.answer(question)
            text, citations = _check(plain.text, plain.ledger)
            cited, invalid = citations.cited, citations.dropped
            with self._tracing.stage(CITE, plain.ledger.sources.values()) as stage:
                stage.keep(plain.ledger.sources[i] for i in cited)
            return Exploration(
                mode, text + render_sources(cited, plain.ledger), invalid_citations=invalid,
                documents=_titles(plain.ledger), cited_documents=_titles(plain.ledger, cited),
                tokens=plain.tokens, duration_ms=elapsed(),
            )

        active = await self._factory.create(autonomous=mode is Mode.TASK, knowledge_only=True, recording=recording)
        root.set_attribute("ragent.run.model", active.model)
        root.set_attribute("ragent.run.fingerprint", active.fingerprint)
        workspace, task = Workspace(), None
        if active.autonomous:
            workspace.begin(question)
            task = self._factory.open_task(workspace)
        # 没有用户，也就没有长期记忆
        deps = RunDeps("", run_id, run_id, RunFacts(run_id), lambda event, data: None, memories=[], task=task)
        result = await active.agent.run(question, deps=deps, usage_limits=UsageLimits(request_limit=active.request_limit))
        text, tokens = str(result.output), result.usage.total_tokens or 0
        steps = sum(1 for message in result.all_messages() if isinstance(message, ModelResponse))
        if task is None:
            return Exploration(mode, text, steps=steps, tokens=tokens, duration_ms=elapsed())

        text, citations = _check(text, task.ledger)
        cited, invalid = citations.cited, citations.dropped
        outcome = task.settle()
        root.set_attribute("ragent.notes", task.trail(self._tracing, citations))
        return Exploration(
            mode, text + render_sources(cited, task.ledger, task.state), str(outcome),
            build_record(task.state, task.ledger, cited, tokens, elapsed()), invalid,
            _titles(task.ledger), _titles(task.ledger, cited), steps, tokens, elapsed(),
        )


def _check(text: str, ledger: Ledger) -> tuple[str, CitationFilter]:
    """返回 (去掉假引用的回答, 引用到了哪些、去掉了哪些)。"""
    citations = CitationFilter(ledger.sources.__contains__)
    return citations.feed(text) + citations.flush(), citations


def _titles(ledger: Ledger, source_ids: list[str] | None = None) -> list[str]:
    """看过的（或引用到的）文档名。"""
    sources = ledger.sources.values() if source_ids is None else [ledger.sources[i] for i in source_ids]
    return list(dict.fromkeys(source.title for source in sources if source.kind == "passage"))
