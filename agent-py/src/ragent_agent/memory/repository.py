"""长期记忆相关的表。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from ragent_agent.ids import Snowflake
from ragent_agent.memory.edit import MemoryEdit, MemoryItem

FLUSH = "FLUSH"
BACKGROUND = "BACKGROUND"
_COLUMNS = "id, conversation_id, role, content, create_time"


@dataclass(frozen=True)
class StoredMessage:
    id: str
    conversation_id: str
    role: str
    content: str
    create_time: datetime


class MemoryRepository:
    def __init__(self, pool: AsyncConnectionPool, ids: Snowflake):
        self._pool = pool
        self._ids = ids

    # ---------------------------------------------------------------- 记忆
    async def active_items(self, user_id: str) -> list[MemoryItem]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, content, source_message_id, expressed_at FROM t_agent_memory"
                " WHERE user_id = %s AND invalid_at IS NULL ORDER BY create_time, id",
                (user_id,),
            )
            return [MemoryItem(*row) for row in await cursor.fetchall()]

    async def commit_flush(self, user_id: str, edit: MemoryEdit) -> None:
        async with self._pool.connection() as conn:
            await self._apply(conn, user_id, FLUSH, edit)

    async def commit_background(self, user_id: str, expected: str | None, following: str, edit: MemoryEdit) -> bool:
        """游标和记忆在同一个事务里提交。游标已经被别人推走就什么都不写。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "UPDATE t_agent_memory_cursor SET last_message_id = %s, update_time = CURRENT_TIMESTAMP"
                " WHERE user_id = %s AND last_message_id IS NOT DISTINCT FROM %s",
                (following, user_id, expected),
            )
            if cursor.rowcount != 1:
                return False
            await self._apply(conn, user_id, BACKGROUND, edit)
            return True

    async def _apply(self, conn: AsyncConnection, user_id: str, source: str, edit: MemoryEdit) -> None:
        for item_id in edit.deletes:
            cursor = await conn.execute(
                "UPDATE t_agent_memory SET invalid_at = CURRENT_TIMESTAMP, update_time = CURRENT_TIMESTAMP"
                " WHERE id = %s AND user_id = %s AND invalid_at IS NULL",
                (item_id, user_id),
            )
            _require_one(cursor.rowcount, item_id)
        for item in edit.updates:
            cursor = await conn.execute(
                "UPDATE t_agent_memory SET content = %s, source_type = %s, source_message_id = %s, expressed_at = %s,"
                " update_time = CURRENT_TIMESTAMP WHERE id = %s AND user_id = %s AND invalid_at IS NULL",
                (item.content, source, item.source_message_id, item.expressed_at, item.id, user_id),
            )
            _require_one(cursor.rowcount, item.id)
        for item in edit.additions:
            await conn.execute(
                "INSERT INTO t_agent_memory (id, user_id, content, source_type, source_message_id, expressed_at)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (self._ids.next_id(), user_id, item.content, source, item.source_message_id, item.expressed_at),
            )

    # ---------------------------------------------------------------- 游标
    async def ensure_cursor(self, user_id: str) -> None:
        """第一次用长期记忆时，从当前最后一条发言开始算，之前的不追溯。"""
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO t_agent_memory_cursor (user_id, last_message_id)"
                " SELECT %s, max(id) FROM t_agent_message WHERE user_id = %s AND role = 'user'"
                " ON CONFLICT (user_id) DO NOTHING",
                (user_id, user_id),
            )

    async def cursor(self, user_id: str) -> tuple[bool, str | None]:
        """(游标是否存在, 最后处理到的消息 ID)。"""
        async with self._pool.connection() as conn:
            result = await conn.execute("SELECT last_message_id FROM t_agent_memory_cursor WHERE user_id = %s", (user_id,))
            row = await result.fetchone()
        return (row is not None, row[0] if row else None)

    # ---------------------------------------------------------------- 消息
    async def user_message(self, user_id: str, message_id: str) -> StoredMessage | None:
        found = await self._messages("id = %s AND role = 'user'", (message_id,), user_id)
        return found[0] if found else None

    async def user_messages_after(self, user_id: str, after: str | None, limit: int) -> list[StoredMessage]:
        return await self._messages("role = 'user' AND id > %s", (after or "",), user_id, limit=limit)

    async def recent_before(self, user_id: str, conversation_id: str, before: str, limit: int) -> list[StoredMessage]:
        found = await self._messages("conversation_id = %s AND id < %s", (conversation_id, before), user_id,
                                     order="DESC", limit=limit)
        return found[::-1]

    async def background_of(self, user_id: str, batch: Sequence[StoredMessage]) -> list[StoredMessage]:
        """这批发言各自所在会话的上下文：从前一句用户提问开始，到这批最后一句为止，不含这批本身。"""
        ranges: dict[str, tuple[str, str]] = {}
        for message in batch:
            first, _ = ranges.get(message.conversation_id, (message.id, message.id))
            ranges[message.conversation_id] = (first, message.id)
        background = []
        for conversation_id, (first, last) in ranges.items():
            background += await self._messages(
                "conversation_id = %s AND id <= %s AND id >= coalesce((SELECT max(id) FROM t_agent_message"
                "  WHERE user_id = %s AND conversation_id = %s AND role = 'user' AND deleted = 0 AND id < %s), '')",
                (conversation_id, last, user_id, conversation_id, first), user_id,
            )
        batch_ids = {message.id for message in batch}
        return sorted((m for m in background if m.id not in batch_ids), key=lambda m: m.id)

    async def _messages(self, where: str, args: tuple, user_id: str, *, order: str = "ASC",
                        limit: int | None = None) -> list[StoredMessage]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                f"SELECT {_COLUMNS} FROM t_agent_message WHERE {where}"
                f" AND user_id = %s AND deleted = 0 AND role IN ('user', 'assistant') ORDER BY id {order} LIMIT %s",
                (*args, user_id, limit),
            )
            return [StoredMessage(r[0], r[1], r[2], r[3] or "", r[4]) for r in await cursor.fetchall()]


def _require_one(count: int, item_id: str | None) -> None:
    if count != 1:
        raise RuntimeError(f"长期记忆 {item_id} 更新了 {count} 行，预期 1 行")
