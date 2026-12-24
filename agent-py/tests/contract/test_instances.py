"""多实例：在 A 上发起，从 B 停止。RAGENT_AGENT_URL 和 RAGENT_AGENT_URL_2 是两个 Java 实例，各接一个 Python。"""

import asyncio
import os
import time

import pytest
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.contract.test_scenarios import ADMIN, TESTER, login
from tests.support.client import AgentClient
from tests.support.scenarios import SCENARIOS, start_long

URLS = [os.environ.get("RAGENT_AGENT_URL"), os.environ.get("RAGENT_AGENT_URL_2")]

pytestmark = pytest.mark.skipif(not all(URLS), reason="没有设置两个实例的地址")


@pytest.fixture
async def clients():
    redis = Redis(**load_settings().redis_params)
    token = await login(redis, TESTER)
    made = [AgentClient(url, token) for url in URLS] + [AgentClient(URLS[1], await login(redis, ADMIN))]
    yield made
    await asyncio.gather(*(c.close() for c in made), redis.aclose())


async def test_stop_from_another_instance(clients):
    a, b, stranger = clients
    running, conversation, task_id = await start_long(a)
    assert (await stranger.stop(task_id)).json["success"] is False
    await asyncio.sleep(0.3)
    assert not running.done()

    # 会话锁也是跨实例的
    busy = await b.chat(SCENARIOS["plain"].question, conversation)
    assert "正在处理中" in busy.json["message"]

    begin = time.monotonic()
    assert (await b.stop(task_id)).json["success"] is True
    reply = await asyncio.wait_for(running, 5)
    assert time.monotonic() - begin < 2
    assert [name for name, _ in reply.events[-2:]] == ["cancel", "done"]

    # 停完马上能在另一个实例接着聊
    follow = await b.chat(SCENARIOS["plain"].question, conversation)
    assert follow.first("finish")["messageStatus"] == "NORMAL"
