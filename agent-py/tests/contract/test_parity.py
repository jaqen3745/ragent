"""和 Java 录制的基线逐条比对。

要先起好依赖和被测服务，再设 RAGENT_AGENT_URL：scripts/infra.sh up/restore/model/mcp/agent
"""

import asyncio
import json
import os
import uuid
from pathlib import Path

import pytest
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.support.normalize import normalize
from tests.support.scenarios import EXCLUSIVE, REGISTRY, Users

FIXTURES = Path(__file__).parents[1] / "fixtures/java/scenarios"
URL = os.environ.get("RAGENT_AGENT_URL")
ADMIN, TESTER = "2001523723396308993", "2001523723396308994"

pytestmark = pytest.mark.skipif(not URL, reason="没有设置 RAGENT_AGENT_URL")


def comparable(node):
    """去掉已知的有意差异，见 docs/contract.md。"""
    if isinstance(node, dict):
        return {
            key: value.split(";")[0] if key == "contentType" else
            "<framework>" if key == "framework" else comparable(value)
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [comparable(item) for item in node]
    return node


async def login(redis: Redis, user_id: str) -> str:
    """按 Sa-Token 的格式写一个登录态。"""
    token = uuid.uuid4().hex
    await redis.set(f"Authorization:login:token:{token}", user_id, ex=3600)
    return token


async def run_all() -> dict:
    """场景互相独立，并行跑完再逐个断言。单用户最多 5 个并发，留一个余量。"""
    redis = Redis(**load_settings().redis_params)
    users = Users(URL, await login(redis, ADMIN), await login(redis, TESTER))
    slots = asyncio.Semaphore(4)
    records = {}

    async def run(name: str) -> None:
        async with slots:
            try:
                records[name] = json.loads(json.dumps(normalize(await REGISTRY[name](users))))
            except Exception as e:  # noqa: BLE001  留到各自的用例里报
                records[name] = e

    await asyncio.gather(*(run(name) for name in REGISTRY if name not in EXCLUSIVE))
    for name in EXCLUSIVE:
        await run(name)
    await users.close()
    await redis.aclose()
    return records


@pytest.fixture(scope="module")
def records() -> dict:
    return asyncio.run(run_all())


@pytest.mark.parametrize("name", REGISTRY)
def test_same_as_java(records, name):
    actual = records[name]
    if isinstance(actual, Exception):
        raise actual
    expected = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    assert comparable(actual) == comparable(expected)
