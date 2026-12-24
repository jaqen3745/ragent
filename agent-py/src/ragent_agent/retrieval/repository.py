"""检索要读的表：术语、意图树、知识库、分块元数据、向量。每次直接查库，控制台改完就生效。"""

import json
import logging
from collections.abc import Iterable, Sequence

from psycopg_pool import AsyncConnectionPool

from ragent_agent.retrieval.types import Chunk, IntentNode

log = logging.getLogger(__name__)

KIND_KB = 0
KIND_MCP = 2


class RetrievalRepository:
    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def term_mappings(self) -> list[tuple[str, str, int]]:
        """(原词, 目标词, 匹配类型)，优先级数值小的、原词长的在前。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT source_term, target_term, match_type FROM t_query_term_mapping"
                " WHERE enabled = 1 AND deleted = 0 AND source_term <> '' AND target_term <> ''"
                " ORDER BY priority, length(source_term) DESC, id"
            )
            return await cursor.fetchall()

    async def intent_leaves(self, kind: int) -> tuple[list[IntentNode], dict[str, IntentNode]]:
        """返回 (指定类型的叶子节点, 全部节点)。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT intent_code, name, parent_code, description, examples, collection_names, collection_name,"
                "  top_k, prompt_snippet, mcp_tool_id, require_confirm, kind"
                " FROM t_intent_node WHERE enabled = 1 AND deleted = 0 ORDER BY level, sort_order, intent_code"
            )
            rows = await cursor.fetchall()
        names = {row[0]: (row[1], row[2]) for row in rows}
        parents = {row[2] for row in rows}
        nodes = {
            row[0]: IntentNode(
                id=row[0], name=row[1], parent_id=row[2], full_path=_full_path(row[0], names),
                description=row[3], examples=_parse_examples(row[0], row[4]),
                collections=_collections(row[5], row[6]), top_k=row[7], prompt_snippet=row[8],
                mcp_tool_id=(row[9] or "").strip() or None, require_confirm=row[10] == 1,
            )
            for row in rows
        }
        leaves = [nodes[row[0]] for row in rows if row[11] == kind and row[0] not in parents]
        return leaves, nodes

    async def active_collections(self) -> dict[str, str]:
        """现存知识库的集合名 → 入库用的向量模型。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT collection_name, embedding_model FROM t_knowledge_base"
                " WHERE deleted = 0 AND collection_name <> '' ORDER BY collection_name"
            )
            return dict(await cursor.fetchall())

    async def search_vectors(self, vector: Sequence[float], collections: Sequence[str], limit: int) -> list[Chunk]:
        literal = "[" + ",".join(map(repr, vector)) + "]"
        async with self._pool.connection() as conn, conn.transaction():
            # 过滤后也要能凑满条数，所以打开迭代扫描（pgvector 0.8 起支持）
            await conn.execute("SET LOCAL hnsw.ef_search = 200")
            await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
            cursor = await conn.execute(
                "SELECT id, content, collection_name, 1 - (embedding <=> %(v)s::vector) FROM t_knowledge_vector"
                " WHERE collection_name = ANY(%(c)s) ORDER BY embedding <=> %(v)s::vector LIMIT %(n)s",
                {"v": literal, "c": list(collections), "n": limit},
            )
            rows = await cursor.fetchall()
        return [Chunk(id=row[0], text=row[1] or "", collection=row[2], score=row[3]) for row in rows]

    async def chunk_metadata(self, chunk_ids: Iterable[str]) -> dict[str, tuple[str, int, str | None]]:
        """分块 ID → (文档 ID, 序号, 文档名)。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT c.id, c.doc_id, c.chunk_index, d.doc_name FROM t_knowledge_chunk c"
                " LEFT JOIN t_knowledge_document d ON d.id = c.doc_id AND d.deleted = 0"
                " WHERE c.id = ANY(%s) AND c.deleted = 0",
                (list(chunk_ids),),
            )
            return {row[0]: (row[1], row[2], row[3]) for row in await cursor.fetchall()}


def _full_path(node_id: str, names: dict[str, tuple[str, str | None]]) -> str:
    path, seen = [], set()
    current: str | None = node_id
    while current in names and current not in seen:
        seen.add(current)
        name, current = names[current]
        path.append(name)
    return " > ".join(reversed(path))


def _collections(names: list | None, single: str | None) -> tuple[str, ...]:
    many = tuple(dict.fromkeys(n.strip() for n in names or [] if isinstance(n, str) and n.strip()))
    return many or ((single.strip(),) if single and single.strip() else ())


def _parse_examples(node_id: str, raw: str | None) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return ()
    try:
        items = json.loads(raw)
    except ValueError:
        items = None
    if not isinstance(items, list):
        log.warning("意图节点的示例不是 JSON 数组, 已忽略: %s", node_id)
        return ()
    return tuple(str(item) for item in items if isinstance(item, (str, int, float)))
