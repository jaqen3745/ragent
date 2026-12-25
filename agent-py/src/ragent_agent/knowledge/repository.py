"""知识空间要读的表。只看得到没删除、没停用的内容。"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from psycopg_pool import AsyncConnectionPool

from ragent_agent.retrieval.types import Chunk

# 关键词要逐段比对正文，库很大时会慢，不能一直占着连接
_SCAN_TIMEOUT_MS = 8000

_FROM = (
    " FROM t_knowledge_chunk c"
    " JOIN t_knowledge_document d ON d.id = c.doc_id AND d.deleted = 0 AND d.enabled = 1"
    " JOIN t_knowledge_base b ON b.id = c.kb_id AND b.deleted = 0"
)
_LIVE = " c.deleted = 0 AND c.enabled = 1"
_COLUMNS = "c.id, c.content, b.collection_name, c.doc_id, d.doc_name, c.chunk_index, d.update_time::date AS updated"


@dataclass(frozen=True)
class Base:
    name: str
    collection: str
    documents: int
    # 里面讲什么，取自意图树上绑定了这个库的分类
    topics: tuple[str, ...] = ()


@dataclass(frozen=True)
class Document:
    id: str
    name: str
    base: str
    passages: int
    updated: date | None = None


class KnowledgeRepository:
    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def bases(self) -> list[Base]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT b.name, b.collection_name, count(d.id) FROM t_knowledge_base b"
                " LEFT JOIN t_knowledge_document d ON d.kb_id = b.id AND d.deleted = 0 AND d.enabled = 1"
                "  AND d.chunk_count > 0"
                " WHERE b.deleted = 0 AND b.collection_name <> ''"
                " GROUP BY b.id, b.name, b.collection_name ORDER BY b.name, b.id"
            )
            return [Base(*row) for row in await cursor.fetchall()]

    async def documents(
        self, collections: Sequence[str] | None, name: str | None, limit: int, offset: int
    ) -> tuple[list[Document], int]:
        """返回 (这一页的文档, 总数)。collections 为 None 表示不限知识库。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT d.id, d.doc_name, b.name, d.chunk_count, d.update_time::date, count(*) OVER () FROM t_knowledge_document d"
                " JOIN t_knowledge_base b ON b.id = d.kb_id AND b.deleted = 0"
                " WHERE d.deleted = 0 AND d.enabled = 1 AND d.chunk_count > 0"
                "  AND (%(c)s::text[] IS NULL OR b.collection_name = ANY(%(c)s))"
                "  AND (%(n)s::text IS NULL OR strpos(lower(d.doc_name), lower(%(n)s)) > 0)"
                " ORDER BY b.name, d.doc_name, d.id LIMIT %(limit)s OFFSET %(offset)s",
                {"c": None if collections is None else list(collections), "n": name, "limit": limit, "offset": offset},
            )
            rows = await cursor.fetchall()
        return [Document(*row[:5]) for row in rows], rows[0][5] if rows else 0

    async def document(self, doc_id: str) -> Document | None:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT d.id, d.doc_name, b.name, d.chunk_count, d.update_time::date FROM t_knowledge_document d"
                " JOIN t_knowledge_base b ON b.id = d.kb_id AND b.deleted = 0"
                " WHERE d.id = %s AND d.deleted = 0 AND d.enabled = 1",
                (doc_id,),
            )
            row = await cursor.fetchone()
        return Document(*row) if row else None

    async def documents_named(self, names: Sequence[str]) -> list[Document]:
        """按名字找文档，不看扩展名。同一份资料有几个版本时，名字后面带括号的也算。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT DISTINCT d.id, d.doc_name, b.name, d.chunk_count, d.update_time::date FROM t_knowledge_document d"
                " JOIN t_knowledge_base b ON b.id = d.kb_id AND b.deleted = 0"
                " JOIN unnest(%s::text[]) n ON n = regexp_replace(d.doc_name, '\\.[^.]+$', '')"
                "  OR strpos(d.doc_name, n || '（') = 1 OR strpos(d.doc_name, n || '(') = 1"
                " WHERE d.deleted = 0 AND d.enabled = 1 AND d.chunk_count > 0 ORDER BY d.doc_name, d.id LIMIT 20",
                (list(names),),
            )
            return [Document(*row) for row in await cursor.fetchall()]

    async def passages(self, doc_id: str, start: int, count: int) -> list[Chunk]:
        """从第 start 段（从 0 数）起连续的几段原文。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                f"SELECT {_COLUMNS}{_FROM} WHERE{_LIVE} AND c.doc_id = %s AND c.chunk_index >= %s"
                " ORDER BY c.chunk_index LIMIT %s",
                (doc_id, start, count),
            )
            return [_chunk(row) for row in await cursor.fetchall()]

    async def search_words(
        self, words: Sequence[str], collections: Sequence[str], doc_ids: Sequence[str] | None, limit: int
    ) -> list[Chunk]:
        """正文里含有这些词的段落。越少见的词越能说明问题，对上它的排在前面，一样时短的在前。分数是命中的词占几成。"""
        async with self._pool.connection() as conn, conn.transaction():
            await conn.execute(f"SET LOCAL statement_timeout = {_SCAN_TIMEOUT_MS}")
            cursor = await conn.execute(
                "WITH scoped AS MATERIALIZED ("
                f" SELECT {_COLUMNS}, ARRAY(SELECT w FROM unnest(%(w)s::text[]) w WHERE strpos(lower(c.content), w) > 0) AS hits"
                f" {_FROM} WHERE{_LIVE} AND b.collection_name = ANY(%(c)s) AND (%(d)s::text[] IS NULL OR c.doc_id = ANY(%(d)s))"
                "), rarity AS ("
                " SELECT w, ln(1 + (SELECT count(*) FROM scoped)::float / count(*)) AS weight FROM scoped, unnest(hits) w GROUP BY w"
                ") SELECT id, content, collection_name, doc_id, doc_name, chunk_index, updated, cardinality(hits) FROM scoped"
                " WHERE cardinality(hits) > 0"
                " ORDER BY (SELECT sum(weight) FROM rarity WHERE w = ANY(hits)) DESC, length(content), doc_id, chunk_index"
                " LIMIT %(n)s",
                {
                    "w": [word.lower() for word in words], "c": list(collections),
                    "d": None if doc_ids is None else list(doc_ids), "n": limit,
                },
            )
            return [_chunk(row, score=row[7] / len(words)) for row in await cursor.fetchall()]

    async def search_in_documents(self, vector: Sequence[float], doc_ids: Sequence[str], limit: int) -> list[Chunk]:
        """只在指定文档里按向量找。先圈出这些文档再逐条算，向量索引圈不了文档。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "WITH scoped AS MATERIALIZED ("
                f" SELECT {_COLUMNS}, v.embedding{_FROM} JOIN t_knowledge_vector v ON v.id = c.id"
                f" WHERE{_LIVE} AND c.doc_id = ANY(%(d)s)"
                ") SELECT id, content, collection_name, doc_id, doc_name, chunk_index, updated,"
                " 1 - (embedding <=> %(v)s::vector) FROM scoped ORDER BY embedding <=> %(v)s::vector LIMIT %(n)s",
                {"d": list(doc_ids), "v": "[" + ",".join(map(repr, vector)) + "]", "n": limit},
            )
            return [_chunk(row, score=row[7]) for row in await cursor.fetchall()]

    async def find_phrase(self, phrase: str) -> list[tuple[Chunk, bool]]:
        """含有这句话的分块，和它现在能不能被检索到。排查用，停用、删除的也找，比对时忽略空白和 Markdown 记号。"""
        plain = "regexp_replace(lower({}), '[\\s*#|>`_~-]+', '', 'g')"
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                f"SELECT {_COLUMNS}, (c.deleted = 0 AND c.enabled = 1 AND d.deleted = 0 AND d.enabled = 1 AND b.deleted = 0"
                "  AND EXISTS (SELECT 1 FROM t_knowledge_vector v WHERE v.id = c.id))"
                " FROM t_knowledge_chunk c JOIN t_knowledge_document d ON d.id = c.doc_id"
                " JOIN t_knowledge_base b ON b.id = c.kb_id"
                f" WHERE strpos({plain.format('c.content')}, {plain.format('%s')}) > 0 LIMIT 20",
                (phrase,),
            )
            return [(_chunk(row), row[7]) for row in await cursor.fetchall()]

    async def rank_of(self, vector: Sequence[float], chunk_id: str, collections: Sequence[str]) -> int | None:
        """只看语义，这个分块在这些库里排第几。排查用。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "WITH scored AS MATERIALIZED (SELECT id, embedding <=> %s::vector AS distance FROM t_knowledge_vector"
                "  WHERE collection_name = ANY(%s))"
                " SELECT (SELECT count(*) FROM scored o WHERE o.distance < t.distance) + 1 FROM scored t WHERE t.id = %s",
                ("[" + ",".join(map(repr, vector)) + "]", list(collections), chunk_id),
            )
            row = await cursor.fetchone()
        return row[0] if row else None

    async def collections_of(self, doc_ids: Sequence[str]) -> dict[str, str]:
        """文档 ID → 所在知识库的集合名。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT d.id, b.collection_name FROM t_knowledge_document d"
                " JOIN t_knowledge_base b ON b.id = d.kb_id AND b.deleted = 0"
                " WHERE d.id = ANY(%s) AND d.deleted = 0 AND d.enabled = 1",
                (list(doc_ids),),
            )
            return dict(await cursor.fetchall())

    async def embedding_of(self, chunk_id: str) -> tuple[list[float], str] | None:
        """(入库时算好的向量, 集合名)。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT embedding::text, collection_name FROM t_knowledge_vector WHERE id = %s", (chunk_id,)
            )
            row = await cursor.fetchone()
        return (json.loads(row[0]), row[1]) if row and row[0] else None


def _chunk(row: Sequence, score: float = 0.0) -> Chunk:
    return Chunk(id=row[0], text=row[1] or "", collection=row[2], score=float(score), doc_id=row[3],
                 doc_name=row[4], index=row[5], updated=row[6])
