"""运行中要读写的会话和消息。会话列表、改名、删除在 Java，表也由 Java 端建。"""

from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from ragent_agent.clock import now_local
from ragent_agent.errors import ClientError
from ragent_agent.ids import Snowflake

TITLE_MAX = 30

NORMAL = "NORMAL"
INTERRUPTED = "INTERRUPTED"
AWAITING_CONFIRM = "AWAITING_CONFIRM"


@dataclass(frozen=True)
class PendingConfirm:
    message_id: str
    title: str
    reply_to: str
    blocks: list[dict[str, Any]]

    @property
    def card(self) -> dict[str, Any]:
        return next(b for b in self.blocks if b["kind"] == "confirm" and b["status"] == "pending")


class ConversationStore:
    def __init__(self, pool: AsyncConnectionPool, ids: Snowflake):
        self._pool = pool
        self._ids = ids

    # ---------------------------------------------------------------- 会话
    async def touch(self, conversation_id: str, user_id: str, question: str) -> str:
        """更新最后活动时间，没有就建，返回标题。"""
        now = now_local()
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "UPDATE t_agent_conversation SET last_time = %s, update_time = %s"
                " WHERE conversation_id = %s AND user_id = %s AND deleted = 0 RETURNING title",
                (now, now, conversation_id, user_id),
            )
            if row := await cursor.fetchone():
                return row[0]
            title = question.strip()[:TITLE_MAX]
            await conn.execute(
                "INSERT INTO t_agent_conversation"
                " (id, conversation_id, user_id, title, last_time, create_time, update_time, deleted)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, 0)",
                (self._ids.next_id(), conversation_id, user_id, title, now, now, now),
            )
            return title

    # ---------------------------------------------------------------- 消息
    async def add_user_message(self, conversation_id: str, user_id: str, content: str) -> str:
        return await self._insert(conversation_id, user_id, "user", content)

    async def add_assistant_message(
        self,
        conversation_id: str,
        user_id: str,
        *,
        content: str,
        thinking: str,
        blocks: list[dict[str, Any]],
        reply_to: str,
        status: str,
        duration_ms: int,
    ) -> str:
        return await self._insert(
            conversation_id, user_id, "assistant", content,
            thinking=thinking if thinking.strip() else None,
            blocks=Jsonb(blocks) if blocks else None,
            reply_to=reply_to, status=status, duration_ms=duration_ms,
        )

    async def _insert(self, conversation_id: str, user_id: str, role: str, content: str, *, thinking=None,
                      blocks=None, reply_to=None, status=NORMAL, duration_ms=None) -> str:
        message_id, now = self._ids.next_id(), now_local()
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO t_agent_message (id, conversation_id, user_id, role, content, thinking_content, blocks,"
                "  reply_to_message_id, message_status, duration_ms, create_time, update_time, deleted)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0)",
                (message_id, conversation_id, user_id, role, content, thinking, blocks,
                 reply_to, status, duration_ms, now, now),
            )
        return message_id

    async def previous_turn(self, conversation_id: str, user_id: str) -> tuple[str, str] | None:
        """上一轮的 (提问, 回答)。确认前后各有一条回复，都算；只取模型的回答，不含系统的中断提示。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, content FROM t_agent_message WHERE conversation_id = %s AND user_id = %s"
                " AND role = 'user' AND deleted = 0 ORDER BY id DESC LIMIT 1",
                (conversation_id, user_id),
            )
            question = await cursor.fetchone()
            if question is None:
                return None
            cursor = await conn.execute(
                "SELECT blocks FROM t_agent_message WHERE conversation_id = %s AND user_id = %s"
                " AND reply_to_message_id = %s AND deleted = 0 ORDER BY id",
                (conversation_id, user_id, question[0]),
            )
            answers = [
                "".join(b.get("text") or "" for b in blocks or [] if b["kind"] == "answer")
                for (blocks,) in await cursor.fetchall()
            ]
        return question[1] or "", "\n\n".join(text for text in answers if text.strip())

    # ---------------------------------------------------------------- 确认卡片
    async def has_pending_confirm(self, conversation_id: str, user_id: str) -> bool:
        async with self._pool.connection() as conn:
            await self._title_of(conn, conversation_id, user_id)
            cursor = await conn.execute(
                "SELECT EXISTS (SELECT 1 FROM t_agent_message WHERE conversation_id = %s AND user_id = %s"
                "  AND message_status = %s AND deleted = 0)",
                (conversation_id, user_id, AWAITING_CONFIRM),
            )
            return (await cursor.fetchone())[0]

    async def get_pending_confirm(self, conversation_id: str, user_id: str, message_id: str) -> PendingConfirm:
        async with self._pool.connection() as conn:
            title = await self._title_of(conn, conversation_id, user_id)
            cursor = await conn.execute(
                "SELECT reply_to_message_id, blocks FROM t_agent_message WHERE id = %s AND conversation_id = %s"
                " AND user_id = %s AND message_status = %s AND deleted = 0",
                (message_id, conversation_id, user_id, AWAITING_CONFIRM),
            )
            row = await cursor.fetchone()
        blocks = (row and row[1]) or []
        if not any(b["kind"] == "confirm" and b["status"] == "pending" for b in blocks):
            raise ClientError("待确认的操作不存在或已处理")
        return PendingConfirm(message_id, title, row[0], blocks)

    async def settle_confirm(self, pending: PendingConfirm, card_status: str) -> None:
        """把卡片改成终态，并解除“有待确认”的状态。

        拒绝时只把卡片点名的调用改成 denied，同批其余的只是随批暂停。同意不等于执行成功，不动工具状态。
        """
        card = pending.card
        card["status"] = card_status
        if card_status == "denied":
            named = {call["toolCallId"] for call in card["calls"]}
            for block in pending.blocks:
                if block["kind"] == "tool" and block["status"] == "awaiting" and block.get("toolCallId") in named:
                    block["status"] = "denied"
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE t_agent_message SET blocks = %s, message_status = %s, update_time = %s WHERE id = %s",
                (Jsonb(pending.blocks), NORMAL, now_local(), pending.message_id),
            )

    @staticmethod
    async def _title_of(conn: AsyncConnection, conversation_id: str, user_id: str) -> str:
        cursor = await conn.execute(
            "SELECT title FROM t_agent_conversation WHERE conversation_id = %s AND user_id = %s AND deleted = 0",
            (conversation_id, user_id),
        )
        row = await cursor.fetchone()
        if row is None:
            raise ClientError("会话不存在")
        return row[0]
