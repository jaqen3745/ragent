"""检索入口。"""

from collections.abc import Sequence
from dataclasses import dataclass

from ragent_agent.llm.router import ModelRouter
from ragent_agent.retrieval.engine import RetrievalEngine
from ragent_agent.retrieval.guidance import detect_ambiguity
from ragent_agent.retrieval.intent import classify_all
from ragent_agent.retrieval.render import render_evidence
from ragent_agent.retrieval.repository import KIND_KB, RetrievalRepository
from ragent_agent.retrieval.rewrite import Rewritten, normalize_terms, rewrite, split_by_rule
from ragent_agent.retrieval.settings import RetrievalSettings
from ragent_agent.retrieval.types import Chunk, Evidence, IntentNode, SubQuestion
from ragent_agent.tracing import DISABLED, Tracing

EMPTY_RESULT = "未在知识库中检索到与该问题相关的内容。"


@dataclass(frozen=True)
class Found:
    chunks: tuple[Chunk, ...] = ()
    # 命中的意图节点上配的回答要求
    rules: tuple[str, ...] = ()
    # 问题对得上几个方向，要先请用户选。这时没有检索
    guidance: str | None = None


class KnowledgeSearch:
    def __init__(self, repository: RetrievalRepository, router: ModelRouter, settings: RetrievalSettings,
                 tracing: Tracing = DISABLED):
        self._repository = repository
        self._router = router
        self._settings = settings
        self._tracing = tracing
        self.engine = RetrievalEngine(repository, router, settings, tracing)

    async def search(self, query: str) -> str:
        """返回给主 Agent 看的文本：证据、请用户选择的提示，或者“没有检索到”。"""
        found = await self.find(query)
        if found.guidance:
            return found.guidance
        if not found.chunks:
            return EMPTY_RESULT
        return render_evidence(found.chunks, found.rules, include_doc_name=self._settings.include_doc_name)

    async def find(self, query: str) -> Found:
        """整题检索：改写、拆分、识别分类，再去对应的知识库里找。"""
        with self._tracing.span("query_rewrite", "chain") as span:
            rewritten = await self.rewrite(query)
            self._tracing.content(span, input=query, output=[rewritten.question, *rewritten.sub_questions])
        with self._tracing.span("intent_resolve", "chain") as span:
            subs, nodes = await self._classify(rewritten)
            self._tracing.content(span, input=rewritten.sub_questions, output=[_summarize(sub) for sub in subs])
        if self._settings.guidance:
            options = self._settings.guidance_max_options
            with self._tracing.span("guidance", "chain"):
                guidance = await detect_ambiguity(self._router, rewritten.question, subs, nodes, options)
            if guidance:
                return Found(guidance=guidance)
        evidence = await self.engine.retrieve(subs)
        return Found(tuple(chunk for item in evidence for chunk in item.chunks), tuple(answer_rules(subs, evidence)))

    async def retrieve(self, query: str) -> tuple[list[SubQuestion], list[Evidence]]:
        """只检索，给评测和普通 RAG 用。不走歧义引导，否则会没有分块可评。"""
        subs, _ = await self._classify(await self.rewrite(query))
        return subs, await self.engine.retrieve(subs)

    async def _classify(self, rewritten: Rewritten) -> tuple[list[SubQuestion], dict[str, IntentNode]]:
        leaves, nodes = await self._repository.intent_leaves(KIND_KB)
        return await classify_all(self._router, rewritten.sub_questions, leaves), nodes

    async def rewrite(self, query: str) -> Rewritten:
        question = normalize_terms(query, await self._repository.term_mappings())
        return await rewrite(self._router, question) if self._settings.rewrite else split_by_rule(question)


def _summarize(sub: SubQuestion) -> dict:
    return {"question": sub.text, "intents": {s.node.full_path: s.score for s in sub.intents}}


def answer_rules(subs: Sequence[SubQuestion], evidence: Sequence[Evidence]) -> list[str]:
    """意图节点上配的回答要求。只有确实检索到内容的意图才带上。"""
    evidenced = {intent_id for item in evidence for intent_id in item.intent_ids}
    rules = [
        f"[{scored.node.full_path}] {scored.node.prompt_snippet.strip()}"
        for sub in subs
        for scored in sub.intents
        if scored.node.id in evidenced and scored.node.prompt_snippet and scored.node.prompt_snippet.strip()
    ]
    return list(dict.fromkeys(rules))
