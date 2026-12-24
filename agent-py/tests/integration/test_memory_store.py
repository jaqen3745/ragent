"""长期记忆的落库、游标和锁。要 PostgreSQL 和 Redis，设 RAGENT_TEST_DB=1 才跑。"""

import asyncio
import os
import uuid

import pytest
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from ragent_agent.config import Memory, load_settings
from ragent_agent.ids import create_snowflake
from ragent_agent.memory.edit import Decision, MemoryItem
from ragent_agent.memory.limits import MemoryLimits
from ragent_agent.memory.repository import MemoryRepository
from ragent_agent.memory.service import MemoryService, Status

pytestmark = pytest.mark.skipif(not os.environ.get("RAGENT_TEST_DB"), reason="没有设置 RAGENT_TEST_DB")


class Judge:
    """对每条来源消息各记一条；fail 时抛异常，gate 用来卡住判断过程。"""

    def __init__(self):
        self.calls, self.fail, self.gate = [], False, None

    async def judge_batch(self, active, messages, background):
        return await self._judge(messages, background)

    async def judge_request(self, active, request, background, later):
        self.later = later
        return await self._judge([request], background)

    async def _judge(self, messages, background):
        self.calls.append(([m.content for m in messages], [m.content for m in background]))
        if self.gate:
            await self.gate.wait()
        if self.fail:
            raise RuntimeError("模型挂了")
        return [Decision("ADD", MemoryItem(None, m.content, m.id, m.create_time)) for m in messages], "说明"


class World:
    def __init__(self, pool, redis, ids):
        self.pool, self.ids, self.judge = pool, ids, Judge()
        self.user = uuid.uuid4().hex[:20]
        self.repository = MemoryRepository(pool, ids)
        self.service = MemoryService(self.repository, self.judge, redis, ids, MemoryLimits.of(Memory()))

    async def say(self, text: str, role: str = "user", conversation: str = "c1") -> str:
        message_id = self.ids.next_id()
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO t_agent_message (id, conversation_id, user_id, role, content) VALUES (%s,%s,%s,%s,%s)",
                (message_id, conversation, self.user, role, text),
            )
        return message_id

    async def memories(self) -> list[str]:
        return await self.service.recall(self.user)


@pytest.fixture
async def world():
    settings = load_settings()
    redis = Redis(**settings.redis_params)
    async with AsyncConnectionPool(kwargs=settings.pg_params, min_size=1, max_size=4, open=False) as pool:
        yield World(pool, redis, await create_snowflake(redis))
    await redis.aclose()


async def test_learning_starts_from_the_first_visit_and_waits_for_three(world):
    await world.say("开通之前说的")
    await world.service.ensure_cursor(world.user)
    await world.say("一")
    await world.say("答", "assistant")
    await world.say("二", conversation="c2")
    assert (await world.service.learn(world.user)).status is Status.WAITING
    await world.say("三")
    outcome = await world.service.learn(world.user)
    assert outcome.status is Status.COMMITTED
    assert await world.memories() == ["一", "二", "三"]
    # 背景带上同会话里前一句提问和中间的回答，但不重复这批发言
    assert world.judge.calls == [(["一", "二", "三"], ["开通之前说的", "答"])]
    assert (await world.service.learn(world.user)).status is Status.WAITING


async def test_failed_judgement_keeps_the_batch_for_next_time(world):
    await world.service.ensure_cursor(world.user)
    for text in "一二三":
        await world.say(text)
    world.judge.fail = True
    assert (await world.service.learn(world.user)).status is Status.FAILED
    world.judge.fail = False
    assert (await world.service.learn(world.user)).status is Status.COMMITTED
    assert await world.memories() == ["一", "二", "三"]


async def test_moved_cursor_writes_nothing(world):
    await world.service.ensure_cursor(world.user)
    for text in "一二三":
        await world.say(text)
    world.judge.gate = asyncio.Event()
    learning = asyncio.create_task(world.service.learn(world.user))
    while not world.judge.calls:
        await asyncio.sleep(0.01)
    async with world.pool.connection() as conn:
        await conn.execute("UPDATE t_agent_memory_cursor SET last_message_id = '1' WHERE user_id = %s", (world.user,))
    world.judge.gate.set()
    assert (await learning).status is Status.FAILED
    assert await world.memories() == []


async def test_only_one_consolidation_at_a_time(world, monkeypatch):
    monkeypatch.setattr("ragent_agent.memory.service._FLUSH_WAIT_SECONDS", 0.3)
    message = await world.say("记住我")
    later = await world.say("改主意了")
    world.judge.gate = asyncio.Event()
    first = asyncio.create_task(world.service.flush(world.user, message))
    while not world.judge.calls:
        await asyncio.sleep(0.01)
    assert (await world.service.flush(world.user, message)).status is Status.BUSY
    world.judge.gate.set()
    assert (await first).changes == ("新增：记住我",)
    assert [m.id for m in world.judge.later] == [later]
    # 同一句话重复整理不会记两遍
    assert (await world.service.flush(world.user, message)).changes == ()


async def test_missing_cursor_and_missing_request_fail(world):
    assert (await world.service.learn(world.user)).status is Status.FAILED
    assert (await world.service.flush(world.user, "1")).status is Status.FAILED


async def test_user_request_waits_for_background_learning(world):
    await world.service.ensure_cursor(world.user)
    for text in "一二三":
        last = await world.say(text)
    world.judge.gate = asyncio.Event()
    learning = asyncio.create_task(world.service.learn(world.user))
    while not world.judge.calls:
        await asyncio.sleep(0.01)
    asking = asyncio.create_task(world.service.flush(world.user, last))
    # 反过来，后台学习不等
    assert (await world.service.learn(world.user)).status is Status.BUSY
    world.judge.gate.set()
    assert (await learning).status is Status.COMMITTED
    assert (await asking).status is Status.COMMITTED
