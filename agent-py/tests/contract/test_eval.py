"""检索评测接口，经 Java 转给 Python。结果和录下的样本比对。"""

import asyncio
import os

import pytest
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.contract.test_scenarios import ADMIN, login
from tests.support import recorded
from tests.support.client import AgentClient

URL = os.environ.get("RAGENT_AGENT_URL")
CASES = recorded.load("retrieval.json")

pytestmark = pytest.mark.skipif(not URL, reason="没有设置 RAGENT_AGENT_URL")


async def collect() -> dict:
    async with Redis(**load_settings().redis_params) as redis:
        client = AgentClient(URL, await login(redis, ADMIN))
        slots = asyncio.Semaphore(4)

        async def ask(question: str) -> dict:
            async with slots:
                return (await client.call("GET", "/rag/eval", params={"question": question})).json["data"]

        answers = await asyncio.gather(*(ask(question) for question in CASES))
        await client.close()
        return dict(zip(CASES, answers, strict=True))


@pytest.fixture(scope="module")
def actual() -> dict:
    return asyncio.run(collect())


@pytest.mark.parametrize("question", CASES, ids=lambda question: question[:20])
def test_same_as_recorded(actual, question):
    mine = actual[question]
    assert mine.pop("latencyMs") >= 0
    recorded.check("retrieval.json", mine, question, "eval")
