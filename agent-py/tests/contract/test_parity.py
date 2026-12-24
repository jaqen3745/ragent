"""和原来全 Java 版录制的基线逐条比对。请求和前端一样打 Java，由它转给 Python。

要先起好依赖和被测服务，再把 RAGENT_AGENT_URL 设成 Java 的地址：scripts/infra.sh up/restore/model/agent/java
"""

import asyncio
import json
import os
import uuid
from pathlib import Path

import httpx
import pytest
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.support.normalize import normalize
from tests.support.scenarios import EXCLUSIVE, REGISTRY, Users

FIXTURES = Path(__file__).parents[1] / "fixtures/java/scenarios"
URL = os.environ.get("RAGENT_AGENT_URL")
MODEL_URL = "http://127.0.0.1:18080"
ADMIN, TESTER = "2001523723396308993", "2001523723396308994"

pytestmark = pytest.mark.skipif(not URL, reason="没有设置 RAGENT_AGENT_URL")


def comparable(node):
    """去掉已知的有意差异，见 docs/contract.md。"""
    if isinstance(node, dict):
        return {
            key: value.split(";")[0] if key == "contentType" else
            "<framework>" if key == "framework" else comparable(value)
            for key, value in node.items() if key != "durationSource"  # 只用来区分新旧数据，已经去掉
        }
    if isinstance(node, list):
        return [comparable(item) for item in node]
    return node


async def login(redis: Redis, user_id: str) -> str:
    """按 Sa-Token 的格式写一个登录态。"""
    token = uuid.uuid4().hex
    await redis.set(f"Authorization:login:token:{token}", user_id, ex=3600)
    return token


def text(message: dict) -> str:
    return message.get("content") or ""


def check_model_request(body: dict) -> list[str]:
    """发给主模型的请求是否规范。基线只能看到输出，这里看输入。"""
    messages, problems = body["messages"], []
    if [m["role"] for m in messages].count("system") != 1 or messages[0]["role"] != "system":
        problems.append("系统提示词不是恰好一条且在最前")
    if any("<system>" in text(m) for m in messages[1:]):
        problems.append("框架往对话里插了自己的消息")
    for i, message in enumerate(messages):
        calls = [c["id"] for c in message.get("tool_calls") or []]
        answers = [m["tool_call_id"] for m in messages[i + 1 : i + 1 + len(calls)] if m["role"] == "tool"]
        if calls != answers:
            problems.append("工具调用和结果对不上")
        if calls and not message.get("reasoning_content"):
            problems.append("带工具调用的消息没有带回思考内容")
    names = {t["function"]["name"] for t in body.get("tools", [])}
    loaded = any("已加载技能「订单变更」" in text(m) for m in messages if m["role"] == "tool")
    if ("cancel_order" in names) != (loaded and bool(names)):
        problems.append("取消订单工具的显示和手册加载状态不一致")
    if any("strict" in t["function"] for t in body.get("tools", [])):
        problems.append("工具声明带了 strict")
    return problems


async def run_all() -> dict:
    """场景互相独立，并行跑完再逐个断言。单用户最多 5 个并发，留一个余量。"""
    redis = Redis(**load_settings().redis_params)
    users = Users(URL, await login(redis, ADMIN), await login(redis, TESTER))
    slots = asyncio.Semaphore(4)
    records = {}
    http = httpx.AsyncClient()
    await http.get(f"{MODEL_URL}/_requests")

    async def run(name: str) -> None:
        async with slots:
            try:
                records[name] = json.loads(json.dumps(normalize(await REGISTRY[name](users))))
            except Exception as e:  # noqa: BLE001  留到各自的用例里报
                records[name] = e

    await asyncio.gather(*(run(name) for name in REGISTRY if name not in EXCLUSIVE))
    for name in EXCLUSIVE:
        await run(name)
    requests = [r["body"] for r in (await http.get(f"{MODEL_URL}/_requests")).json() if r["kind"] == "main"]
    records["_requests"] = requests
    await asyncio.gather(users.close(), redis.aclose(), http.aclose())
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


def test_model_requests_are_well_formed(records):
    requests = records["_requests"]
    assert len(requests) > 40
    assert {problem for body in requests for problem in check_model_request(body)} == set()
