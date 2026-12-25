"""检索评测接口，经 Java 转给 Python。检索得对不对由 tests/retrieval 看，这里只看接口给的内容。"""

import os

import pytest
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.contract.test_scenarios import ADMIN, login
from tests.support import recorded
from tests.support.client import AgentClient

URL = os.environ.get("RAGENT_AGENT_URL")
QUESTION = "AirPods 拆封后是否支持七天无理由退货"

pytestmark = pytest.mark.skipif(not URL, reason="没有设置 RAGENT_AGENT_URL")


async def test_same_as_recorded():
    async with Redis(**load_settings().redis_params) as redis:
        client = AgentClient(URL, await login(redis, ADMIN))
        mine = (await client.call("GET", "/rag/eval", params={"question": QUESTION})).json["data"]
        await client.close()
    assert mine.pop("latencyMs") >= 0
    # 和对话时用的是同一套检索
    assert mine["retrievedChunkIds"] == recorded.load("retrieval.json")[QUESTION]["chunks"]
    recorded.check("eval.json", mine)
