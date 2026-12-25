"""普通 RAG：检索一次，读一遍，回答。没有工具、没有循环。

单独可用，也是任务自主的对照组：同一个模型、同一套检索、同样的引用规则，差别只在会不会自己探索。
"""

from collections.abc import Callable
from dataclasses import dataclass

from pydantic_ai.direct import model_request_stream
from pydantic_ai.messages import (
    ModelRequest,
    PartDeltaEvent,
    PartStartEvent,
    SystemPromptPart,
    UserPromptPart,
)
from pydantic_ai.models.openai import OpenAIChatModel

from ragent_agent.agent.model import chat_settings
from ragent_agent.config import AgentSettings
from ragent_agent.llm.text import load_prompt
from ragent_agent.retrieval.facade import KnowledgeSearch, answer_rules
from ragent_agent.retrieval.render import render_evidence
from ragent_agent.task.ledger import Ledger
from ragent_agent.tracing import DISABLED, Tracing

_NO_EVIDENCE = "（没有检索到相关资料）"


@dataclass(frozen=True)
class PlainAnswer:
    # 引用还没核对过
    text: str
    ledger: Ledger
    tokens: int


class PlainRag:
    def __init__(self, search: KnowledgeSearch, model: OpenAIChatModel, settings: AgentSettings, *,
                 include_doc_name: bool = True, tracing: Tracing = DISABLED):
        self._tracing = tracing
        self._search = search
        self._model = model
        self._settings = settings
        self._include_doc_name = include_doc_name

    async def answer(self, question: str, on_text: Callable[[], None] = lambda: None) -> PlainAnswer:
        """on_text 在每次有新的字出来时调用。"""
        subs, evidence = await self._search.retrieve(question)
        chunks = [chunk for item in evidence for chunk in item.chunks]
        ledger = Ledger()
        labels, _ = ledger.add_passages(chunks)
        material = _NO_EVIDENCE
        if chunks:
            material = render_evidence(chunks, answer_rules(subs, evidence), labels=labels,
                                       include_doc_name=self._include_doc_name)
        request = ModelRequest([
            SystemPromptPart(load_prompt("plain-rag")), UserPromptPart(f"{material}\n\n问题：{question}"),
        ])
        async with model_request_stream(self._model, [request], model_settings=chat_settings(self._settings),
                                        instrument=self._tracing.instrumentation) as stream:
            async for event in stream:
                if isinstance(event, PartStartEvent | PartDeltaEvent) and stream.get().text:
                    on_text()
        response = stream.get()
        return PlainAnswer((response.text or "").strip(), ledger, response.usage.total_tokens or 0)
