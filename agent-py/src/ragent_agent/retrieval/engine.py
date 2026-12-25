"""按子问题检索：定范围 → 向量召回 → 去重 → 补元数据 → 精排 → 证据闸门。"""

import asyncio
import dataclasses
import logging
import math
from collections.abc import Mapping, Sequence
from itertools import zip_longest

from ragent_agent.llm.router import ModelRouter
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.retrieval.settings import RetrievalSettings
from ragent_agent.retrieval.types import Chunk, Evidence, Scope, SubQuestion
from ragent_agent.tracing import DISABLED, Stage, Tracing, warn

log = logging.getLogger(__name__)


class RetrievalEngine:
    def __init__(self, repository: RetrievalRepository, router: ModelRouter, settings: RetrievalSettings,
                 tracing: Tracing = DISABLED):
        self._repository = repository
        self._router = router
        self._settings = settings
        self._tracing = tracing

    async def retrieve(self, subs: Sequence[SubQuestion]) -> list[Evidence]:
        active = await self._repository.active_collections()
        return await asyncio.gather(*(self._retrieve_one(i, sub, active) for i, sub in enumerate(subs, 1)))

    async def _retrieve_one(self, number: int, sub: SubQuestion, active: Mapping[str, str]) -> Evidence:
        """一个子问题失败只损失它自己。"""
        scope = resolve_scope(sub, list(active), self._settings)
        with self._tracing.stage(f"retrieve #{number}") as stage:
            span = stage.span
            try:
                with self._tracing.stage("recall") as recall:
                    chunks = await self._recall(sub.text, scope, active)
                    recall.keep(chunks)
                    recall_scope(self._tracing, recall, sub.text, [*scope.collections, *scope.supplement])
                chunks = (await self.refine(sub.text, chunks))[: self._settings.top_k]
            except Exception:
                log.exception("子问题检索失败，按没有结果处理")
                warn(span, "检索失败，按没有结果处理")
                chunks = []
            stage.keep(chunks)
            span.set_attribute("ragent.rag.chunk_count", len(chunks))
            self._tracing.content(
                span,
                input={"question": sub.text, "directed": scope.directed, "collections": scope.collections,
                       "supplement": scope.supplement},
                output=[_locate(chunk) for chunk in chunks],
            )
        return Evidence(sub.text, tuple(chunks), eligible_intents(sub, scope, chunks))

    # ---------------------------------------------------------------- 召回
    async def _recall(self, question: str, scope: Scope, models: Mapping[str, str]) -> list[Chunk]:
        """问题要用知识库入库时的模型算向量，所以按模型分组查，再合到一起。"""
        if not scope.collections:
            log.warning("没有可用的知识库，跳过检索")
            return []
        primary, extra = split_quota(scope, self._settings) if scope.directed else (self._settings.recall_budget, 0)
        groups: dict[str, tuple[list[str], list[str]]] = {}
        for part, names in enumerate((scope.collections, scope.supplement if extra > 0 else ())):
            for name in names:
                groups.setdefault(models[name], ([], []))[part].append(name)
        found = await asyncio.gather(
            *(self._recall_by(model, question, *parts, primary, extra) for model, parts in groups.items())
        )
        directed = interleave([d for d, _ in found])[:primary]
        supplement = interleave([s for _, s in found])[:extra]
        return by_score([*directed, *supplement])

    async def _recall_by(
        self, model: str, question: str, collections: list[str], supplement: list[str], primary: int, extra: int
    ) -> tuple[list[Chunk], list[Chunk]]:
        """一个模型不可用，只损失用它的库。"""
        try:
            async with asyncio.timeout(self._settings.timeout):
                vector = normalize(await self._router.embed(question, model))
                return await asyncio.gather(
                    self._search(vector, collections, primary), self._supplement(vector, supplement, extra)
                )
        except Exception as e:  # noqa: BLE001
            log.error("向量召回失败，按没有结果处理, 模型: %s, 知识库: %s, 原因: %s",
                      model, [*collections, *supplement], e or type(e).__name__)
            return [], []

    async def _supplement(self, vector: Sequence[float], collections: Sequence[str], limit: int) -> list[Chunk]:
        """补充名额是兜底，失败了不能连累已经命中的库。"""
        try:
            return await self._search(vector, collections, limit)
        except Exception as e:  # noqa: BLE001
            log.warning("补充范围检索失败，只丢弃补充结果, 原因: %s", e)
            return []

    async def _search(self, vector: Sequence[float], collections: Sequence[str], limit: int) -> list[Chunk]:
        if not collections:
            return []
        return by_score(await self._repository.search_vectors(vector, collections, limit))

    # ---------------------------------------------------------------- 后处理
    async def refine(self, question: str, chunks: list[Chunk]) -> list[Chunk]:
        """每一步失败就跳过这一步，用上一步的结果继续。"""
        unique: dict[str, Chunk] = {}
        for chunk in chunks:
            unique.setdefault(chunk.id, chunk)
        chunks = list(unique.values())
        for step in (self._enrich, self._rerank, self._gate):
            if not chunks:
                break
            try:
                with self._tracing.stage(step.__name__.strip("_"), chunks) as stage:
                    chunks = await step(question, chunks)
                    stage.keep(chunks)
            except Exception:
                log.exception("检索后处理 %s 失败，跳过这一步", step.__name__)
        return chunks

    async def _enrich(self, question: str, chunks: list[Chunk]) -> list[Chunk]:
        metadata = await self._repository.chunk_metadata(chunk.id for chunk in chunks)
        return [
            dataclasses.replace(chunk, doc_id=found[0], index=found[1], doc_name=found[2])
            if (found := metadata.get(chunk.id)) else chunk
            for chunk in chunks
        ]

    async def _rerank(self, question: str, chunks: list[Chunk]) -> list[Chunk]:
        if not self._settings.rerank:
            return chunks
        # 同模板文档的续段正文里没有产品名，带上文档名精排才分得清
        with_name = self._settings.include_doc_name
        documents = [f"{c.doc_name}\n{c.text}" if with_name and c.doc_name else c.text for c in chunks]
        hits = await self._router.rerank(question, documents, self._settings.top_k)
        return [dataclasses.replace(chunks[hit.index], rerank_score=hit.score) for hit in hits]

    async def _gate(self, question: str, chunks: list[Chunk]) -> list[Chunk]:
        """检索总会返回最像的几条。最高分都不够，说明库里没有答案，整批丢弃。"""
        minimum = self._settings.min_rerank_score
        scores = [c.rerank_score for c in chunks if c.rerank_score is not None and math.isfinite(c.rerank_score)]
        if minimum <= 0:
            return chunks
        if not scores:
            log.warning("没有精排分可读，证据闸门放行 %d 条", len(chunks))
            return chunks
        if max(scores) >= minimum:
            return chunks
        log.info("最高精排分 %.4f 低于下限 %s，丢弃全部 %d 条", max(scores), minimum, len(chunks))
        return []


def recall_scope(tracing: Tracing, stage: Stage, question: str, collections: Sequence[str], *,
                 words: Sequence[str] | None = None) -> None:
    """召回环节统一记下问法和范围，没召回时靠它判断是范围不对、名次靠后还是原文没有这些词。"""
    scope = {"question": question, "collections": list(collections)}
    tracing.content(stage.span, input=scope | ({"words": list(words)} if words else {}))


def _locate(chunk: Chunk) -> dict:
    """追踪里只记是哪一段和分数。原文在工具输出里有，不重复记。"""
    return {"doc": chunk.doc_name, "index": chunk.index, "score": round(chunk.score, 4), "rerank": chunk.rerank_score}


def resolve_scope(sub: SubQuestion, active: Sequence[str], settings: RetrievalSettings) -> Scope:
    """意图够明确就只查它绑定的库，其余库留少量补充名额；否则查全部。"""
    everything = Scope(False, tuple(active))
    intents = tuple(s for s in sub.intents if s.score >= settings.min_intent_score and s.node.collections)
    if not intents or max(s.score for s in intents) < settings.confidence_threshold:
        return everything
    # 知识库删了不会回写意图节点，绑定的库要和现存的取交集
    bound = dict.fromkeys(name for s in intents for name in s.node.collections)
    targets = tuple(name for name in bound if name in active)
    if not targets:
        log.warning("意图绑定的知识库都已失效，改为检索全部: %s", list(bound))
        return everything
    return Scope(True, targets, tuple(name for name in active if name not in bound), intents)


def split_quota(scope: Scope, settings: RetrievalSettings) -> tuple[int, int]:
    """(命中库条数, 补充条数)。节点可以自己指定召回条数，补充至少 1 条，但不能挤掉命中库。"""
    depths = [s.node.top_k if s.node.top_k and s.node.top_k > 0 else settings.recall_budget for s in scope.intents]
    budget = max(depths)
    if settings.candidate_limit > 0:
        budget = min(budget, settings.candidate_limit)
    if not scope.supplement or settings.supplement_ratio <= 0:
        return budget, 0
    # 四舍五入。round 遇到 0.5 是取偶数
    extra = min(budget - 1, max(1, math.floor(budget * settings.supplement_ratio + 0.5)))
    return budget - extra, extra


def eligible_intents(sub: SubQuestion, scope: Scope, chunks: Sequence[Chunk]) -> frozenset[str]:
    """意图的回答要求能不能用：收窄检索过的意图，必须真的有它的库的内容留下来。"""
    if not chunks:
        return frozenset()
    directed = {s.node.id for s in scope.intents} if scope.directed else set()
    surviving = {chunk.collection for chunk in chunks}
    return frozenset(
        s.node.id for s in sub.intents if s.node.id not in directed or surviving & set(s.node.collections)
    )


def by_score(chunks: list[Chunk]) -> list[Chunk]:
    return sorted(chunks, key=lambda chunk: -chunk.score)


def interleave(groups: Sequence[Sequence[Chunk]]) -> list[Chunk]:
    """不同模型的相似度不能直接比大小，截断前按名次轮流取。只有一组时顺序不变。"""
    return [chunk for row in zip_longest(*groups) for chunk in row if chunk is not None]


def normalize(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(math.fsum(value * value for value in vector))
    return [value / norm for value in vector] if norm > 0 else list(vector)
