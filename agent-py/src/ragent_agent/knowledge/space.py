"""知识空间的入口。"""

import asyncio
import dataclasses
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass

from ragent_agent.knowledge.repository import Base, Document, KnowledgeRepository
from ragent_agent.llm.router import ModelRouter
from ragent_agent.retrieval.engine import RetrievalEngine, interleave, normalize, recall_scope
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.retrieval.settings import RetrievalSettings
from ragent_agent.retrieval.types import Chunk
from ragent_agent.tracing import DISABLED, Tracing

log = logging.getLogger(__name__)

READ_MAX = 12
OUTLINE_PASSAGES = 1000
_WORDS_MAX = 8
_RELATED = 6
# 相邻段落几乎总是最像的，多取一些再去掉同一篇的
_RELATED_POOL = 40
# 名次融合的常数，取常用值
_RRF = 60
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", re.MULTILINE)
_LEAD = 40


@dataclass(frozen=True)
class Section:
    """目录里的一项。没有标题的文档用每段开头几个字代替。"""

    index: int
    level: int
    title: str


@dataclass(frozen=True)
class Outline:
    document: Document
    sections: tuple[Section, ...]
    # 文档太长，只列了前面一部分
    truncated: bool


@dataclass(frozen=True)
class Range:
    """检索范围，都为 None 表示全部。"""

    collections: tuple[str, ...] | None = None
    doc_ids: tuple[str, ...] | None = None


class KnowledgeSpace:
    def __init__(self, repository: KnowledgeRepository, retrieval: RetrievalRepository, engine: RetrievalEngine,
                 router: ModelRouter, settings: RetrievalSettings, tracing: Tracing = DISABLED):
        self._repository = repository
        self._retrieval = retrieval
        self._engine = engine
        self._router = router
        self._settings = settings
        self._tracing = tracing

    # ---------------------------------------------------------------- 浏览和阅读
    async def bases(self) -> list[Base]:
        return await self._repository.bases()

    async def documents(self, collections: Sequence[str] | None = None, name: str | None = None, *,
                        limit: int = 50, offset: int = 0) -> tuple[list[Document], int]:
        return await self._repository.documents(collections, name, limit, offset)

    async def document(self, doc_id: str) -> Document | None:
        return await self._repository.document(doc_id)

    async def outline(self, doc_id: str) -> Outline | None:
        document = await self._repository.document(doc_id)
        if document is None:
            return None
        passages = await self._repository.passages(doc_id, 0, OUTLINE_PASSAGES)
        return Outline(document, tuple(sections_of(passages)), document.passages > len(passages))

    async def read(self, doc_id: str, start: int, count: int) -> list[Chunk]:
        with self._tracing.stage("read") as stage:
            found = await self._repository.passages(doc_id, max(start, 0), min(max(count, 1), READ_MAX))
            stage.keep(found)
        return found

    # ---------------------------------------------------------------- 检索
    async def search(self, query: str, within: Range = Range()) -> list[Chunk]:
        """按原话查，不改写：语义和关键词各找一遍，合起来精排。"""
        with self._tracing.stage("knowledge_search") as stage:
            by_words, by_meaning = await asyncio.gather(
                self._quietly(self.search_words(query, within)), self._quietly(self._recall(query, within))
            )
            limit = self._settings.candidate_limit
            merged = fuse([by_meaning, by_words])[: limit if limit > 0 else None]
            found = (await self._engine.refine(query, merged))[: self._settings.top_k]
            # 证据闸门看的是语义，字面上确实出现过的不该因此丢掉
            found = found or by_words[: self._settings.top_k]
            stage.keep(found)
            self._tracing.content(stage.span, input=query)
        return found

    async def search_words(self, query: str, within: Range = Range()) -> list[Chunk]:
        """正文里要真的出现这些词，词之间用空格隔开。适合编号、人名、专有名词。"""
        words = list(dict.fromkeys(query.lower().split()))[:_WORDS_MAX]
        collections = await self._collections(within)
        if not words or not collections:
            return []
        with self._tracing.stage("recall_words") as stage:
            found = await self._repository.search_words(words, list(collections), within.doc_ids, self._settings.top_k)
            stage.keep(found)
            recall_scope(self._tracing, stage, query, list(collections), words=words)
        return found

    async def _recall(self, query: str, within: Range) -> list[Chunk]:
        with self._tracing.stage("recall") as stage:
            found = await self._by_meaning(query, within)
            stage.keep(found)
            recall_scope(self._tracing, stage, query, list(await self._collections(within)))
        return found

    async def _by_meaning(self, query: str, within: Range) -> list[Chunk]:
        """向量要用知识库入库时的模型算，不同模型的结果按名次轮流取。"""
        if within.doc_ids is not None:
            located = await self._repository.collections_of(within.doc_ids)
        else:
            located = {}
        groups: dict[str, list[str]] = {}
        for collection, model in (await self._collections(within)).items():
            groups.setdefault(model, []).append(collection)

        async def recall(model: str, collections: list[str]) -> list[Chunk]:
            async with asyncio.timeout(self._settings.timeout):
                vector = normalize(await self._router.embed(query, model))
                if within.doc_ids is None:
                    return await self._retrieval.search_vectors(vector, collections, self._settings.recall_budget)
                doc_ids = [doc_id for doc_id, collection in located.items() if collection in collections]
                return await self._repository.search_in_documents(vector, doc_ids, self._settings.recall_budget)

        return interleave(await asyncio.gather(*(self._quietly(recall(m, c)) for m, c in groups.items())))

    async def related(self, chunk_id: str, limit: int = _RELATED) -> list[Chunk]:
        """别的文档里和这一段讲得最像的内容。用入库时算好的向量，不用再调模型。"""
        anchor = await self._repository.embedding_of(chunk_id)
        if anchor is None:
            return []
        vector, collection = anchor
        active = await self._retrieval.active_collections()
        peers = [name for name, model in active.items() if model == active.get(collection)]
        if collection not in peers:
            return []
        pool = [c for c in await self._retrieval.search_vectors(vector, peers, _RELATED_POOL) if c.id != chunk_id]
        metadata = await self._retrieval.chunk_metadata([chunk_id, *(c.id for c in pool)])
        own = metadata.get(chunk_id, (None,))[0]
        others = [
            dataclasses.replace(c, doc_id=found[0], index=found[1], doc_name=found[2])
            for c in pool if (found := metadata.get(c.id)) and found[0] != own
        ]
        with self._tracing.stage("related") as stage:
            stage.keep(others[:limit])
        return others[:limit]

    # ---------------------------------------------------------------- 内部
    async def _collections(self, within: Range) -> dict[str, str]:
        """范围里的集合 → 向量模型。限定了文档就看文档在哪个库。"""
        active = await self._retrieval.active_collections()
        if within.doc_ids is not None:
            names = set((await self._repository.collections_of(within.doc_ids)).values())
        elif within.collections is not None:
            names = set(within.collections)
        else:
            return active
        return {name: model for name, model in active.items() if name in names}

    @staticmethod
    async def _quietly(search) -> list[Chunk]:
        """一路失败只损失这一路。"""
        try:
            return await search
        except Exception as e:  # noqa: BLE001
            log.warning("检索的其中一路失败, 原因: %s", e or type(e).__name__)
            return []


def fuse(rankings: Sequence[Sequence[Chunk]]) -> list[Chunk]:
    """几路结果的分数没法直接比，按名次合并。"""
    scores: dict[str, float] = {}
    chunks: dict[str, Chunk] = {}
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, 1):
            scores[chunk.id] = scores.get(chunk.id, 0) + 1 / (_RRF + rank)
            chunks.setdefault(chunk.id, chunk)
    return sorted(chunks.values(), key=lambda chunk: -scores[chunk.id])


def sections_of(passages: Sequence[Chunk]) -> list[Section]:
    titled = [
        Section(p.index or 0, len(mark), title) for p in passages for mark, title in _HEADING.findall(p.text)
    ]
    if titled:
        return titled
    return [Section(p.index or 0, 1, " ".join(p.text.split())[:_LEAD]) for p in passages if p.text.strip()]
