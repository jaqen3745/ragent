"""会话上下文的存取，落在 t_agent_state。

同一张表里还有 Java（AgentScope）写的状态，靠 state_key 区分，互不解析。
"""

import dataclasses
import json
import re
from dataclasses import dataclass, field

from psycopg_pool import AsyncConnectionPool
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter, ModelRequest

STATE_KEY = "pydantic_ai"
_VERSION = 1
# jsonb 存不了 NUL 字符。前面有奇数个反斜杠的 \u0000 才是真正的转义
_NUL_ESCAPE = re.compile(r"(?<!\\)((?:\\\\)*)\\u0000")


@dataclass
class SessionState:
    messages: list[ModelMessage] = field(default_factory=list)
    # 等用户确认的工具调用：id → 是否由用户裁决。False 表示只是随同批一起暂停
    pending: dict[str, bool] = field(default_factory=dict)


def dump_state(state: SessionState) -> str:
    # 框架在每条请求上都附一份人设。不存，下次运行会用当时生效的人设重新填
    messages = [
        dataclasses.replace(m, instructions=None) if isinstance(m, ModelRequest) else m for m in state.messages
    ]
    text = json.dumps(
        {
            "version": _VERSION,
            "messages": ModelMessagesTypeAdapter.dump_python(messages, mode="json"),
            "pending": state.pending,
        },
        ensure_ascii=False,
    )
    return _NUL_ESCAPE.sub(r"\1", text)


def parse_state(payload: dict) -> SessionState:
    if payload.get("version") != _VERSION:
        raise ValueError(f"不支持的会话状态版本: {payload.get('version')}")
    return SessionState(
        messages=ModelMessagesTypeAdapter.validate_python(payload["messages"]),
        pending=payload["pending"],
    )


async def save_state(pool: AsyncConnectionPool, user_id: str, session_id: str, state: SessionState) -> None:
    async with pool.connection() as conn:
        await conn.execute(
            """
            INSERT INTO t_agent_state (user_id, session_id, state_key, payload)
            VALUES (%s, %s, %s, %s::jsonb)
            ON CONFLICT (user_id, session_id, state_key)
            DO UPDATE SET payload = EXCLUDED.payload, update_time = CURRENT_TIMESTAMP
            """,
            (user_id, session_id, STATE_KEY, dump_state(state)),
        )


async def load_state(pool: AsyncConnectionPool, user_id: str, session_id: str) -> SessionState:
    async with pool.connection() as conn:
        cursor = await conn.execute(
            "SELECT payload FROM t_agent_state WHERE user_id = %s AND session_id = %s AND state_key = %s",
            (user_id, session_id, STATE_KEY),
        )
        row = await cursor.fetchone()
    return parse_state(row[0]) if row else SessionState()
