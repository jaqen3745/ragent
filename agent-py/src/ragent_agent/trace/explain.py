"""这句话为什么没用上：把一段原文在链路里的去向说成人话。"""

import json
from dataclasses import dataclass
from enum import StrEnum

from ragent_agent.knowledge.repository import KnowledgeRepository
from ragent_agent.llm.router import ModelRouter
from ragent_agent.retrieval.engine import normalize
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.retrieval.types import Chunk
from ragent_agent.trace.checks import ADOPT, CITE, Attempt, follow, label
from ragent_agent.trace.recorder import RunTrace


class Layer(StrEnum):
    DATA = "资料"
    RETRIEVAL = "检索"
    JUDGEMENT = "判断"
    ANSWER = "回答"


@dataclass(frozen=True)
class Verdict:
    layer: Layer
    summary: str
    details: tuple[str, ...] = ()


class Explainer:
    def __init__(self, knowledge: KnowledgeRepository, retrieval: RetrievalRepository, router: ModelRouter):
        self._knowledge = knowledge
        self._retrieval = retrieval
        self._router = router

    async def why(self, trace: RunTrace, phrase: str) -> Verdict:
        """phrase 是正确答案在资料里的原话。"""
        found = await self._knowledge.find_phrase(phrase)
        if not found:
            return Verdict(Layer.DATA, "知识库里没有这句话：没有入库，或者解析、分块时丢了")
        usable = [chunk for chunk, searchable in found if searchable]
        places = "、".join(chunk.trace_item[2] for chunk, _ in found)
        if not usable:
            return Verdict(Layer.DATA, f"这句话在{places}，但文档或分块已停用、删除，或者没有向量")
        ids = {chunk.id for chunk in usable}
        attempts = follow(trace, ids)
        final = {a.step["name"]: a for a in attempts if a.step["name"] in (ADOPT, CITE)}
        lookups = [a for a in attempts if a.step["name"] not in (ADOPT, CITE)]
        details = [await self._describe(a, usable[0]) for a in lookups]

        if (cite := final.get(CITE)) and cite.lost is None:
            return Verdict(Layer.ANSWER, f"回答已经引用了这段（{places}），问题在怎么理解和表述", tuple(details))
        if any(a.lost is None for a in lookups):
            taken = (adopt := final.get(ADOPT)) and adopt.lost is None
            reason = "写进了结论，但回答没有引用" if taken else "没有采用"
            return Verdict(Layer.JUDGEMENT, f"看到了这段（{places}），{reason}", tuple(details))
        if not lookups:
            return Verdict(Layer.JUDGEMENT, f"这句话在{places}，但这次没有查过资料")
        # 走得最远的那次最说明问题
        best = max(lookups, key=lambda a: len(a.passed))
        if best.passed:
            return Verdict(Layer.RETRIEVAL, f"召回了这段（{places}），在“{label(best.lost)}”这一步被筛掉", tuple(details))
        return Verdict(Layer.RETRIEVAL, f"这句话在{places}，但每次都没有召回", tuple(details))

    async def _describe(self, attempt: Attempt, target: Chunk) -> str:
        if attempt.lost is None:
            return f"{attempt.where}：找到了"
        scope = attempt.lost.get("input")
        text = f"{attempt.where}：在“{label(attempt.lost)}”没有了"
        if attempt.passed:
            return text + (f"，之前的分数是 {attempt.score}" if attempt.score is not None else "")
        return text + await self._why_not_recalled(scope, target)

    async def _why_not_recalled(self, scope: object, target: Chunk) -> str:
        """范围里没有它所在的库、原文没有要找的词，还是名次太靠后。"""
        try:
            data = json.loads(scope) if isinstance(scope, str) else {}
            question, collections = data["question"], data["collections"]
        except (ValueError, KeyError, TypeError):
            return ""
        if target.collection not in collections:
            return f"：只查了 {'、'.join(collections)}，它在 {target.collection}"
        if words := data.get("words"):
            missing = [word for word in words if word not in target.text.lower()]
            return f"：原文里没有“{'、'.join(missing)}”" if missing else "：词都有，但名次靠后"
        model = (await self._retrieval.active_collections()).get(target.collection)
        if model is None:
            return ""
        rank = await self._knowledge.rank_of(normalize(await self._router.embed(question, model)), target.id, collections)
        return f"：按“{question}”查，它的语义排在第 {rank} 名" if rank else ""
