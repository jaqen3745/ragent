"""长期记忆：每轮带上已有记忆，用户主动要求时立刻整理，攒够几句后后台学习。"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from enum import Enum

from redis.asyncio import Redis

from ragent_agent.ids import Snowflake
from ragent_agent.memory.edit import CapacityExceeded, Decision, MemoryEdit, plan_edit
from ragent_agent.memory.judge import MemoryJudge
from ragent_agent.memory.limits import MemoryLimits
from ragent_agent.memory.lock import try_lease
from ragent_agent.memory.repository import MemoryRepository

log = logging.getLogger(__name__)

_LOCK_KEY = "ragent:agent:memory-lock:{user}"
_LEARN_MIN = 3
_LEARN_MAX = 50
_BACKGROUND = 6
_LATER = 20
# 用户要求“记住”“清空”时，等正在进行的后台学习多久
_FLUSH_WAIT_SECONDS = 15
_POLL_SECONDS = 0.2


class Status(Enum):
    DISABLED = "长期记忆功能当前未开启，本次内容不会被记住"
    BUSY = "另一次记忆整理正在进行，这次调用没有执行新的记忆变更"
    FAILED = "记忆整理没有完成（读取、判断或校验未通过），这次没有写入任何变更"
    CAPACITY = "这次要记下的内容超出了长期记忆的容量上限，这次没有写入任何变更"
    UNKNOWN = "记忆整理的提交结果无法确认，可能已写入也可能没有"
    COMMITTED = "整理完成"
    # 以下只用于后台学习
    WAITING = "还没攒够"


@dataclass(frozen=True)
class Outcome:
    status: Status
    changes: tuple[str, ...] = ()
    explanation: str = ""

    def describe(self) -> str:
        """给主 Agent 看的结果，它据此告诉用户记住了没有。"""
        if self.status is not Status.COMMITTED:
            return self.status.value
        text = "整理完成，这次没有产生记忆变更。"
        if self.changes:
            text = "整理完成，本次实际发生的记忆变更如下：\n- " + "\n- ".join(self.changes)
        return f"{text}\n判定说明：{self.explanation}" if self.explanation else text


class MemoryService:
    def __init__(self, repository: MemoryRepository, judge: MemoryJudge, redis: Redis, ids: Snowflake,
                 limits: MemoryLimits):
        self._repository = repository
        self._judge = judge
        self._redis = redis
        self._ids = ids
        self._limits = limits
        self.enabled = limits.long_term_enabled

    async def recall(self, user_id: str) -> list[str]:
        """读不到就当没有，不影响回答。"""
        if not self.enabled:
            return []
        try:
            return [item.content for item in await self._repository.active_items(user_id)]
        except Exception:
            log.exception("长期记忆读取失败，本次不带记忆, userId: %s", user_id)
            return []

    async def ensure_cursor(self, user_id: str) -> None:
        """必须在写入本轮提问之前调用，否则第一句话会被算进“之前的不追溯”。"""
        if not self.enabled:
            return
        try:
            await self._repository.ensure_cursor(user_id)
        except Exception:
            log.exception("长期记忆游标初始化失败，本轮发言暂不进后台学习, userId: %s", user_id)

    async def flush(self, user_id: str, message_id: str) -> Outcome:
        """按用户这句话立刻整理。这是用户的明确要求，撞上后台学习时等一会儿，不直接放弃。"""
        return await self._exclusive(user_id, lambda: self._flush(user_id, message_id), wait=_FLUSH_WAIT_SECONDS)

    async def learn(self, user_id: str, around: Callable[[], AbstractContextManager] = nullcontext) -> Outcome:
        """后台学习，攒够几句才真正调用模型。around 只包住真正学习的那一段。"""
        return await self._exclusive(user_id, lambda: self._learn(user_id, around))

    async def _exclusive(
        self, user_id: str, work: Callable[[], Awaitable[Outcome]], wait: float = 0
    ) -> Outcome:
        if not self.enabled:
            return Outcome(Status.DISABLED)
        key, owner = _LOCK_KEY.format(user=user_id), self._ids.next_id()
        deadline = time.monotonic() + wait
        while (lease := await try_lease(self._redis, key, owner)) is None and time.monotonic() < deadline:
            await asyncio.sleep(_POLL_SECONDS)
        if lease is None:
            return Outcome(Status.BUSY)
        try:
            return await work()
        finally:
            await lease.release()

    async def _flush(self, user_id: str, message_id: str) -> Outcome:
        repository = self._repository

        async def judge() -> tuple[MemoryEdit, str]:
            request = await repository.user_message(user_id, message_id)
            if request is None:
                raise LookupError("找不到本轮请求")
            background = await repository.recent_before(user_id, request.conversation_id, request.id, _BACKGROUND)
            later = await repository.user_messages_after(user_id, request.id, _LATER)
            active = await repository.active_items(user_id)
            return self._plan(active, *await self._judge.judge_request(active, request, background, later))

        async def commit(edit: MemoryEdit) -> bool:
            if edit:
                await repository.commit_flush(user_id, edit)
            return True

        return await self._judge_and_commit(user_id, judge, commit)

    async def _learn(self, user_id: str, around: Callable[[], AbstractContextManager]) -> Outcome:
        repository = self._repository
        exists, position = await repository.cursor(user_id)
        if not exists:
            # 游标只在发起对话时建。这里补建的话，会把没处理过的发言当成处理过
            log.warning("长期记忆游标缺失，本次不学习, userId: %s", user_id)
            return Outcome(Status.FAILED)
        batch = await repository.user_messages_after(user_id, position, _LEARN_MAX)
        if len(batch) < _LEARN_MIN:
            return Outcome(Status.WAITING)

        async def judge() -> tuple[MemoryEdit, str]:
            active = await repository.active_items(user_id)
            background = await repository.background_of(user_id, batch)
            return self._plan(active, *await self._judge.judge_batch(active, batch, background))

        async def commit(edit: MemoryEdit) -> bool:
            return await repository.commit_background(user_id, position, batch[-1].id, edit)

        with around():
            return await self._judge_and_commit(user_id, judge, commit)

    def _plan(self, active, decisions: list[Decision], explanation: str) -> tuple[MemoryEdit, str]:
        return plan_edit(active, decisions, self._limits.memory_max), explanation

    async def _judge_and_commit(
        self, user_id: str, judge: Callable[[], Awaitable[tuple[MemoryEdit, str]]],
        commit: Callable[[MemoryEdit], Awaitable[bool]],
    ) -> Outcome:
        try:
            edit, explanation = await judge()
        except CapacityExceeded as e:
            log.warning("长期记忆放不下，没有写入, userId: %s, %s", user_id, e)
            return Outcome(Status.CAPACITY)
        except Exception as e:  # noqa: BLE001
            log.warning("长期记忆判断失败，没有写入, userId: %s, 原因: %s", user_id, e or type(e).__name__)
            return Outcome(Status.FAILED)
        try:
            if not await commit(edit):
                log.warning("长期记忆游标已被推走，本批没有写入, userId: %s", user_id)
                return Outcome(Status.FAILED)
        except Exception:
            # 提交时断线，可能写进去了也可能没有，如实说不知道
            log.exception("长期记忆提交出错，是否写入无法确认, userId: %s", user_id)
            return Outcome(Status.UNKNOWN)
        log.info("长期记忆整理完成, userId: %s, 变更 %d 条", user_id, len(edit.changes))
        return Outcome(Status.COMMITTED, tuple(edit.changes), explanation)
