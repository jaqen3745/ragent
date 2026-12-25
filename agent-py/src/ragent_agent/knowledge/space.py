"""知识空间的入口。"""

import asyncio
import dataclasses
import logging
import re
from collections.abc import Awaitable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from opentelemetry import trace

from ragent_agent.knowledge.repository import Base, Document, KnowledgeRepository
from ragent_agent.llm.router import ModelRouter
from ragent_agent.retrieval.engine import RetrievalEngine, interleave, normalize, recall_scope
from ragent_agent.retrieval.repository import KIND_KB, RetrievalRepository
from ragent_agent.retrieval.settings import RetrievalSettings
from ragent_agent.retrieval.terms import normalize_terms
from ragent_agent.retrieval.types import Chunk
from ragent_agent.tracing import DISABLED, Tracing, warn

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
_NEAREST = 3
_SURE = 2
_TITLE = re.compile(r"《([^《》\n]{2,60})》")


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


@dataclass(frozen=True)
class Found:
    chunks: tuple[Chunk, ...] = ()
    # 意图树上给这些资料配的回答要求
    rules: tuple[str, ...] = ()
    # 最像的几段也不够相关时，chunks 为空，放在这里
    nearest: tuple[Chunk, ...] = ()
    # 有一路没查成时为 False，结果可能不全
    complete: bool = True
    # 按意思看都不够相关，只是因为含有给的关键词才给出来
    weak: bool = False


WEAK_NOTE = "（下面这些只是含有给的关键词，按意思看和问题相关度低，先确认说的是不是要找的事）"


class SearchFailed(Exception):
    """没查成。不代表没有资料。"""


class KnowledgeSpace:
    def __init__(self, repository: KnowledgeRepository, retrieval: RetrievalRepository, engine: RetrievalEngine,
                 router: ModelRouter, settings: RetrievalSettings, tracing: Tracing = DISABLED):
        self._repository = repository
        self._retrieval = retrieval
        self.engine = engine
        self._router = router
        self._settings = settings
        self._tracing = tracing

    # ---------------------------------------------------------------- 浏览和阅读
    async def bases(self) -> list[Base]:
        bases, nodes = await asyncio.gather(self._repository.bases(), self._retrieval.intent_leaves(KIND_KB))
        return [
            dataclasses.replace(base, topics=tuple(
                f"{node.name}（{node.description.strip()}）" if node.description and node.description.strip() else node.name
                for node in nodes if base.collection in node.collections))
            for base in bases
        ]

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
    async def search(self, query: str = "", keywords: Sequence[str] = (), within: Range = Range(),
                     limit: int | None = None) -> Found:
        """query 按意思找，keywords 找正文里真的出现这些词的，两个都给就合起来精排。

        只有 query 里配置过的术语会换成资料里的说法。keywords 要原样找，换了反而找不到正文里本来就那么写的。

        什么都没找到、又有哪一路没查成时，抛 SearchFailed：没查成和没有是两回事。
        """
        limit = limit or self._settings.top_k
        mappings, collections = await asyncio.gather(self._retrieval.term_mappings(), self._collections(within))
        query = normalize_terms(query.strip(), mappings)
        words = _words(keywords)
        with self._tracing.stage("knowledge_search") as stage:
            self._tracing.content(stage.span, input={"query": query, "keywords": words, "limit": limit})
            by_meaning, by_words = await asyncio.gather(
                self._attempt(self._by_meaning(query, collections, within)) if query else _skipped(),
                self._attempt(self._by_words(words, collections, within)) if words else _skipped(),
            )
            tried = [way for way, wanted in ((by_meaning, query), (by_words, words)) if wanted]
            complete = all(way.complete for way in tried)
            if not complete and not any(way.chunks for way in tried):
                raise SearchFailed("没查成，也没有别的结果可用")
            found = await self._select(query, by_meaning.chunks, by_words.chunks, limit)
            found = dataclasses.replace(found, complete=complete, rules=await self._rules(found.chunks))
            stage.keep(found.chunks)
        return found

    async def _select(self, query: str, by_meaning: list[Chunk], by_words: list[Chunk], limit: int) -> Found:
        if not query:
            return Found(tuple(by_words[:limit]))
        pool = self._settings.candidate_limit
        merged = fuse([by_meaning, by_words])[: pool if pool > 0 else None]
        ranked = await self.engine.refine(query, merged, limit)
        # 一批资料写法雷同时，精排会让它们占满名额。字面上对得最准的几段保底留下
        sure = [chunk for chunk in by_words[: min(_SURE, limit // 2)] if chunk.id not in {c.id for c in ranked}]
        with self._tracing.stage("gate", ranked) as stage:
            if self.engine.relevant(ranked):
                found = Found((*ranked[: limit - len(sure)], *sure))
            elif exact := [chunk for chunk in by_words if chunk.score >= 1][:limit]:
                # 精排看的是意思，给的词都真的出现过的不该因此丢掉
                found = Found(tuple(exact), weak=True)
            else:
                found = Found(nearest=tuple(ranked[:_NEAREST]))
            stage.keep(found.chunks)
        return found

    async def _rules(self, chunks: Sequence[Chunk]) -> tuple[str, ...]:
        """意图树上配的回答要求。查到了哪个库的内容，就带上绑定那个库的。"""
        hit = {chunk.collection for chunk in chunks}
        if not hit:
            return ()
        return tuple(
            f"[{node.full_path}] {node.prompt_snippet.strip()}" for node in await self._retrieval.intent_leaves(KIND_KB)
            if node.prompt_snippet and node.prompt_snippet.strip() and hit & set(node.collections)
        )

    async def _by_words(self, words: list[str], collections: Mapping[str, str], within: Range) -> "_Way":
        """正文里要真的出现这些词。适合编号、人名、专有名词。"""
        if not collections:
            return _Way()
        with self._tracing.stage("recall_words") as stage:
            recall_scope(self._tracing, stage, " ".join(words), list(collections), words=words)
            found = await self._repository.search_words(
                words, list(collections), within.doc_ids, self._settings.recall_budget)
            stage.keep(found)
        return _Way(found)

    async def _by_meaning(self, query: str, collections: Mapping[str, str], within: Range) -> "_Way":
        """向量要用知识库入库时的模型算，不同模型的结果按名次轮流取。一个模型不可用，只损失用它的库。"""
        located = {} if within.doc_ids is None else await self._repository.collections_of(within.doc_ids)
        groups: dict[str, list[str]] = {}
        for collection, model in collections.items():
            groups.setdefault(model, []).append(collection)

        async def recall(model: str, names: list[str]) -> _Way:
            async with asyncio.timeout(self._settings.timeout):
                vector = normalize(await self._router.embed(query, model))
                if within.doc_ids is None:
                    return _Way(await self._retrieval.search_vectors(vector, names, self._settings.recall_budget))
                doc_ids = [doc_id for doc_id, collection in located.items() if collection in names]
                return _Way(await self._repository.search_in_documents(vector, doc_ids, self._settings.recall_budget))

        with self._tracing.stage("recall") as stage:
            recall_scope(self._tracing, stage, query, list(collections))
            parts = await asyncio.gather(*(self._attempt(recall(m, names)) for m, names in groups.items()))
            found = interleave([part.chunks for part in parts])
            stage.keep(found)
        return _Way(found, all(part.complete for part in parts))

    async def _attempt(self, search: Awaitable["_Way"]) -> "_Way":
        """一路失败只损失这一路，但要记下来。"""
        try:
            return await search
        except Exception as e:  # noqa: BLE001
            log.warning("检索的其中一路失败, 原因: %s", e or type(e).__name__)
            warn(trace.get_current_span(), "检索的其中一路失败")
            return _Way(complete=False)

    async def mentioned(self, chunks: Sequence[Chunk]) -> list[Document]:
        """原文里用《》提到的、库里也有的其他文档。"""
        names = {name.strip() for chunk in chunks for name in _TITLE.findall(chunk.text)}
        if not names:
            return []
        seen = {chunk.doc_id for chunk in chunks}
        return [document for document in await self._repository.documents_named(sorted(names)) if document.id not in seen]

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
            dataclasses.replace(c, doc_id=found[0], index=found[1], doc_name=found[2], updated=found[3])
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


@dataclass(frozen=True)
class _Way:
    """一路查找的结果。"""

    chunks: list[Chunk] = field(default_factory=list)
    # 有没有全部查成
    complete: bool = True


async def _skipped() -> _Way:
    return _Way()


def _words(keywords: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(word.lower().strip() for word in keywords if word.strip()))[:_WORDS_MAX]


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
