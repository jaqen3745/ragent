"""任务记录：做了什么、认知怎么变的、结论依据什么。一个提问一行，确认写操作后续跑的更新同一行。"""

from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from ragent_agent.clock import now_local
from ragent_agent.task.ledger import Ledger
from ragent_agent.task.state import TaskState


class TaskStore:
    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def save(self, user_id: str, conversation_id: str, question_id: str, record: dict[str, Any]) -> None:
        now = now_local()
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO t_agent_task (question_message_id, user_id, conversation_id, goal, outcome, stopped_by,"
                "  record, create_time, update_time) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (question_message_id) DO UPDATE SET goal = EXCLUDED.goal, outcome = EXCLUDED.outcome,"
                "  stopped_by = EXCLUDED.stopped_by, record = EXCLUDED.record, update_time = EXCLUDED.update_time",
                (question_id, user_id, conversation_id, record["goal"], record["outcome"], record["stoppedBy"],
                 Jsonb(record), now, now),
            )

    async def load(self, user_id: str, question_id: str) -> dict[str, Any] | None:
        """只能看自己的，会话删了就看不到。"""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT t.record FROM t_agent_task t JOIN t_agent_conversation c"
                " ON c.conversation_id = t.conversation_id AND c.user_id = t.user_id AND c.deleted = 0"
                " WHERE t.question_message_id = %s AND t.user_id = %s",
                (question_id, user_id),
            )
            row = await cursor.fetchone()
        return row[0] if row else None


def build_record(state: TaskState, constraints: list[str], ledger: Ledger, cited: list[str], tokens: int, duration_ms: int) -> dict[str, Any]:
    """来源只留结论和回答用到的，连同当时的原文：知识库之后可能会改。"""
    used = state.used_sources() | set(cited)
    record = {
        "goal": state.goal,
        "followups": state.followups,
        "understanding": state.understanding,
        "constraints": constraints,
        "outcome": str(state.outcome) if state.outcome else None,
        "unresolved": state.unresolved,
        "stoppedBy": state.stopped_by,
        "subgoals": [subgoal.model_dump() for subgoal in state.subgoals.values()],
        "claims": [
            claim.model_dump() | {"standing": str(state.standing(claim.id))} for claim in state.claims.values()
        ],
        "gaps": [gap.model_dump() for gap in state.gaps.values()],
        "moves": [move.model_dump(exclude={"signature"}) for move in state.moves],
        "revisions": [revision.model_dump() for revision in state.revisions],
        "cited": cited,
        "sources": [source.model_dump() for source in ledger.sources.values() if source.id in used],
        "metrics": {
            "steps": state.steps,
            "moves": len(state.moves),
            "repeated": sum(1 for move in state.moves if move.status == "repeated"),
            "fresh": sum(move.fresh for move in state.moves),
            "tokens": tokens,
            "durationMs": duration_ms,
        },
    }
    return _without_nul(record)


def _without_nul(value: Any) -> Any:
    """jsonb 存不了 NUL 字符。"""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_without_nul(item) for item in value]
    if isinstance(value, dict):
        return {key: _without_nul(item) for key, item in value.items()}
    return value
