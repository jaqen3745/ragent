"""召回之后的处理：补元数据 → 精排，以及判断够不够相关。"""

import dataclasses
import logging
import math
from collections.abc import Sequence
from itertools import zip_longest

from ragent_agent.llm.router import ModelRouter
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.retrieval.settings import RetrievalSettings
from ragent_agent.retrieval.types import Chunk
from ragent_agent.tracing import DISABLED, Stage, Tracing

log = logging.getLogger(__name__)


class RetrievalEngine:
    def __init__(self, repository: RetrievalRepository, router: ModelRouter, settings: RetrievalSettings,
                 tracing: Tracing = DISABLED):
        self._repository = repository
        self._router = router
        self._settings = settings
        self._tracing = tracing

    async def refine(self, question: str, chunks: list[Chunk], limit: int) -> list[Chunk]:
        """留下最相关的 limit 条。每一步失败就跳过这一步，用上一步的结果继续。"""
        for step in (self._enrich, self._rerank):
            if not chunks:
                break
            try:
                with self._tracing.stage(step.__name__.strip("_"), chunks) as stage:
                    chunks = await step(question, chunks, limit)
                    stage.keep(chunks)
            except Exception:
                log.exception("检索后处理 %s 失败，跳过这一步", step.__name__)
        return chunks[:limit]

    async def _enrich(self, question: str, chunks: list[Chunk], limit: int) -> list[Chunk]:
        metadata = await self._repository.chunk_metadata(chunk.id for chunk in chunks)
        return [
            dataclasses.replace(chunk, doc_id=found[0], index=found[1], doc_name=found[2], updated=found[3])
            if (found := metadata.get(chunk.id)) else chunk
            for chunk in chunks
        ]

    async def _rerank(self, question: str, chunks: list[Chunk], limit: int) -> list[Chunk]:
        if not self._settings.rerank:
            return chunks
        # 同模板文档的续段正文里没有产品名，带上文档名精排才分得清
        with_name = self._settings.include_doc_name
        documents = [f"{c.doc_name}\n{c.text}" if with_name and c.doc_name else c.text for c in chunks]
        hits = await self._router.rerank(question, documents, limit)
        return [dataclasses.replace(chunks[hit.index], rerank_score=hit.score) for hit in hits]

    def relevant(self, chunks: Sequence[Chunk]) -> bool:
        """检索总会返回最像的几条。最高分都不够，说明库里多半没有答案。没有精排分可看时放行。"""
        minimum = self._settings.min_rerank_score
        scores = [c.rerank_score for c in chunks if c.rerank_score is not None and math.isfinite(c.rerank_score)]
        if minimum <= 0 or not scores or max(scores) >= minimum:
            return True
        log.info("最高精排分 %.4f 低于下限 %s，%d 条都不够相关", max(scores), minimum, len(chunks))
        return False


def recall_scope(tracing: Tracing, stage: Stage, question: str, collections: Sequence[str], *,
                 words: Sequence[str] | None = None) -> None:
    """召回环节统一记下问法和范围，没召回时靠它判断是范围不对、名次靠后还是原文没有这些词。"""
    scope = {"question": question, "collections": list(collections)}
    tracing.content(stage.span, input=scope | ({"words": list(words)} if words else {}))


def interleave(groups: Sequence[Sequence[Chunk]]) -> list[Chunk]:
    """不同模型的相似度不能直接比大小，按名次轮流取。只有一组时顺序不变。"""
    return [chunk for row in zip_longest(*groups) for chunk in row if chunk is not None]


def normalize(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(math.fsum(value * value for value in vector))
    return [value / norm for value in vector] if norm > 0 else list(vector)
