"""一次带检索的对话能不能看到完整链路。被测服务要打开追踪并指向测试用模型服务，见 RAGENT_AGENT_URL_TRACED。"""

import asyncio
import json
import os

import httpx
import pytest
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.contract.test_scenarios import MODEL_URL, TESTER, login
from tests.support.client import AgentClient
from tests.support.scripts import GUARD_BLOCKED, SCENARIOS

URL = os.environ.get("RAGENT_AGENT_URL_TRACED")

pytestmark = pytest.mark.skipif(not URL, reason="没有设置 RAGENT_AGENT_URL_TRACED")


async def collect() -> tuple[dict, dict[str, list[dict]]]:
    async with Redis(**load_settings().redis_params) as redis, httpx.AsyncClient() as http:
        client = AgentClient(URL, await login(redis, TESTER))
        await http.get(f"{MODEL_URL}/_spans")
        meta, traces = {}, {}
        for name in ("search", "max_iters", "model_error"):
            reply = await client.chat(SCENARIOS[name].question)
            meta[name] = reply.first("meta")
        await client.chat(GUARD_BLOCKED)
        await client.close()
        # 导出器攒批发送，默认 5 秒一次
        for _ in range(40):
            for span in (await http.get(f"{MODEL_URL}/_spans")).json():
                traces.setdefault(span["trace"], []).append(span)
            roots = {s["attributes"].get("ragent.task.id") for t in traces.values() for s in t if s["parent"] is None}
            if {m["taskId"] for m in meta.values()} <= roots:
                break
            await asyncio.sleep(0.25)
    return meta, traces


@pytest.fixture(scope="module")
def collected():
    meta, traces = asyncio.run(collect())
    by_task = {}
    for spans in traces.values():
        root = next(s for s in spans if s["parent"] is None)
        by_task[root["attributes"].get("ragent.task.id") or root["name"] + root["id"]] = (root, spans)
    return meta, by_task


def purposes(spans) -> list[str]:
    found = [s["attributes"]["ragent.generation.purpose"] for s in spans
             if s["attributes"].get("langfuse.observation.type") == "generation"]
    return sorted(found)


def test_search_shows_every_stage(collected):
    meta, runs = collected
    root, spans = runs[meta["search"]["taskId"]]
    names = {s["name"].split(" qwen")[0] for s in spans}
    assert {"ragent.run.ask", "query_rewrite", "intent_resolve", "retrieve #1", "rerank"} <= names
    assert any("search_knowledge" in s["name"] for s in spans)
    assert purposes(spans) == ["embedding", "intent_classify", "main", "main", "query_rewrite", "rerank"]
    # 每个节点都连得回根，并且带着身份
    by_id = {s["id"]: s for s in spans}
    for span in spans:
        assert span["attributes"]["langfuse.session.id"] == meta["search"]["conversationId"], span["name"]
        assert span["attributes"]["langfuse.user.id"] == TESTER
        assert span["parent"] is None or span["parent"] in by_id, span["name"]
    tool = next(s for s in spans if "search_knowledge" in s["name"])
    rewrite = next(s for s in spans if s["name"] == "query_rewrite")
    assert rewrite["parent"] == tool["id"]
    assert root["attributes"]["ragent.run.outcome"] == "completed"
    assert root["attributes"]["langfuse.observation.input"] == SCENARIOS["search"].question
    usage = next(s for s in spans if s["attributes"].get("ragent.generation.purpose") == "query_rewrite")
    assert json.loads(usage["attributes"]["langfuse.observation.usage_details"])["input"] > 0


def test_final_answer_and_failures_are_marked(collected):
    meta, runs = collected
    _, spans = runs[meta["max_iters"]["taskId"]]
    assert purposes(spans) == ["final_answer"] + ["main"] * 10
    root, spans = runs[meta["model_error"]["taskId"]]
    assert root["attributes"]["ragent.run.outcome"] == "failed"
    assert root["attributes"]["langfuse.observation.level"] == "ERROR"
    assert any(s["error"] for s in spans)


def test_blocked_question_leaves_no_trace(collected):
    _, runs = collected
    text = json.dumps([spans for _, spans in runs.values()], ensure_ascii=False)
    assert GUARD_BLOCKED not in text
    assert "input_guard" not in text


def test_no_empty_learn_traces(collected):
    """没攒够发言时不学习，不该留下空链路。"""
    _, runs = collected
    assert all(len(spans) > 1 for _, spans in runs.values())
