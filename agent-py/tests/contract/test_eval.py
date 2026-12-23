"""检索评测接口：经 Java 转给 Python，和原来全 Java 版的结果比对。"""

import asyncio
import json
import os
from pathlib import Path

import pytest
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.contract.test_parity import ADMIN, login
from tests.support.client import AgentClient

URL = os.environ.get("RAGENT_AGENT_URL")
BASELINE = json.loads((Path(__file__).parents[1] / "fixtures/java/retrieval.json").read_text(encoding="utf-8"))

pytestmark = pytest.mark.skipif(not URL, reason="没有设置 RAGENT_AGENT_URL")


async def collect() -> dict:
    async with Redis(**load_settings().redis_params) as redis:
        client = AgentClient(URL, await login(redis, ADMIN))
        slots = asyncio.Semaphore(4)

        async def ask(question: str) -> dict:
            async with slots:
                return (await client.call("GET", "/rag/eval", params={"question": question})).json["data"]

        questions = [case["question"] for case in BASELINE]
        answers = await asyncio.gather(*(ask(question) for question in questions))
        await client.close()
        return dict(zip(questions, answers, strict=True))


@pytest.fixture(scope="module")
def actual() -> dict:
    return asyncio.run(collect())


def by_chunk(result: dict) -> dict:
    """三个分块级列表按下标对应。原来的先后取决于 Java 的 Map 遍历，不比顺序。"""
    rows = zip(result["retrievedContexts"], result["retrievedContextDocIds"], strict=True)
    return dict(zip(result["retrievedChunkIds"], rows, strict=True))


@pytest.mark.parametrize("case", BASELINE, ids=[c["question"][:20] for c in BASELINE])
def test_same_as_java(actual, case):
    mine, java = actual[case["question"]], case["eval"]
    assert mine.pop("latencyMs") >= 0
    assert mine.keys() == java.keys()
    assert by_chunk(mine) == by_chunk(java)
    assert set(mine["retrievedDocIds"]) == set(java["retrievedDocIds"])
    assert len(mine["retrievedDocIds"]) == len(java["retrievedDocIds"])
    for key in ("hasKb", "subIntents", "intentLeafIds"):
        assert mine[key] == java[key]
