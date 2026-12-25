"""trace 模式的开关和存取。"""

import logging
from dataclasses import asdict
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from ragent_agent.clock import now_local
from ragent_agent.trace.checks import find_issues
from ragent_agent.trace.recorder import RunTrace

log = logging.getLogger(__name__)

_KEY = "ragent:agent-py:trace-mode:{scope}"
EVERYONE = "all"
# 链路里有用户的提问和资料原文，不长期保留
_KEEP_DAYS = 7
_COLUMNS = ("task_id, trace_id, user_id, conversation_id, question_message_id, kind, question, outcome, model,"
            " fingerprint, issues, spans, duration_ms, create_time")


class TraceMode:
    """放在 Redis 里，各实例都生效，到时间自己过期。"""

    def __init__(self, redis: Redis):
        self._redis = redis

    async def wanted(self, user_id: str) -> bool:
        """查不了就当没开，不能影响对话。"""
        try:
            return any(await self._redis.mget(_KEY.format(scope=EVERYONE), _KEY.format(scope=user_id)))
        except Exception as e:  # noqa: BLE001
            log.warning("trace 模式的开关读取失败，按没开处理, 原因: %s", e or type(e).__name__)
            return False

    async def enable(self, scope: str, minutes: int) -> None:
        await self._redis.set(_KEY.format(scope=scope), "1", ex=minutes * 60)

    async def disable(self) -> list[str]:
        """全部关掉，返回关了哪些。"""
        active = await self.active()
        if active:
            await self._redis.delete(*(_KEY.format(scope=scope) for scope in active))
        return list(active)

    async def active(self) -> dict[str, int]:
        """开着的范围 → 还剩多少秒。"""
        prefix = _KEY.format(scope="")
        keys = [key.decode() async for key in self._redis.scan_iter(f"{prefix}*")]
        return {key.removeprefix(prefix): await self._redis.ttl(key) for key in keys}


class TraceStore:
    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def save(self, trace: RunTrace, *, task_id: str, user_id: str, conversation_id: str, question_id: str,
                   kind: str) -> None:
        root = trace.root
        extra = root.get("extra") or {}
        async with self._pool.connection() as conn:
            await conn.execute(f"DELETE FROM t_agent_trace WHERE create_time < now() - interval '{_KEEP_DAYS} days'")
            await conn.execute(
                f"INSERT INTO t_agent_trace ({_COLUMNS}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (task_id) DO NOTHING",
                (task_id, trace.trace_id, user_id, conversation_id, question_id, kind, root.get("input"),
                 extra.get("run.outcome"), extra.get("run.model"), extra.get("run.fingerprint"),
                 Jsonb([asdict(issue) for issue in find_issues(trace)]), Jsonb(clean(trace.spans)), root["ms"],
                 now_local()),
            )

    async def find(self, key: str) -> list[dict[str, Any]]:
        """按任务 ID、提问的消息 ID 或会话 ID 找，先后排好。"""
        return await self._query("WHERE %s IN (task_id, question_message_id, conversation_id) ORDER BY create_time", (key,))

    async def recent(self, limit: int) -> list[dict[str, Any]]:
        return (await self._query("ORDER BY create_time DESC LIMIT %s", (limit,)))[::-1]

    async def _query(self, tail: str, args: tuple) -> list[dict[str, Any]]:
        async with self._pool.connection() as conn:
            rows = await (await conn.execute(f"SELECT {_COLUMNS} FROM t_agent_trace {tail}", args)).fetchall()
        return [dict(zip(_COLUMNS.replace("\n", "").replace(" ", "").split(","), row, strict=True)) for row in rows]


def clean(value: Any) -> Any:
    """jsonb 存不了 NUL 字符。"""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, (list, tuple)):
        return [clean(item) for item in value]
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    return value
