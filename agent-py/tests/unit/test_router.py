import json

import httpx
import pytest

from ragent_agent.config import AiSettings
from ragent_agent.llm.health import HealthBoard
from ragent_agent.llm.router import FAST, ModelCallError, ModelRouter, RerankHit

SETTINGS = AiSettings.model_validate({
    "providers": {
        "bailian": {"url": "http://a", "api-key": "k", "endpoints": {"chat": "/c", "rerank": "/r", "embedding": "/e"}},
        "deepseek": {"url": "http://b", "endpoints": {"chat": "/c"}},
    },
    "selection": {"failure-threshold": 2, "open-duration-ms": 30000},
    "chat": {
        "candidates": [
            {"id": "one", "provider": "bailian", "model": "m1"},
            {"id": "two", "provider": "deepseek", "model": "m2"},
        ],
        "tiers": {"fast": {"candidates": ["one", "missing", "two"], "timeout-ms": 5000}},
    },
    "embedding": {"default-model": "e", "candidates": [{"id": "e", "provider": "bailian", "model": "e", "dimension": 2}]},
    "rerank": {
        "default-model": "r",
        "candidates": [
            {"id": "noop", "provider": "noop", "model": "noop", "priority": 100},
            {"id": "r", "provider": "bailian", "model": "r", "priority": 1},
        ],
    },
})


def build(handler) -> tuple[ModelRouter, list]:
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((request.url.host, body))
        return handler(request.url.host, body)

    return ModelRouter(SETTINGS, httpx.AsyncClient(transport=httpx.MockTransport(respond))), seen


def answer(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


async def test_falls_back_then_trips_the_breaker():
    router, seen = build(lambda host, _: httpx.Response(500, text="x") if host == "a" else answer("ok"))
    for _ in range(3):
        assert await router.chat([], FAST, purpose="test") == "ok"
    # 连续两次失败后熔断，第三次不再打第一个候选
    assert [host for host, _ in seen] == ["a", "b", "a", "b", "b"]
    assert seen[0][1]["enable_thinking"] is False
    assert seen[1][1]["thinking"] == {"type": "disabled"}


async def test_rejected_content_does_not_count_as_failure():
    rejected = httpx.Response(400, json={"error": {"code": "data_inspection_failed", "message": "用户原话"}})
    router, seen = build(lambda host, _: rejected if host == "a" else answer("ok"))
    for _ in range(3):
        await router.chat([], FAST, purpose="test")
    assert [host for host, _ in seen] == ["a", "b"] * 3


async def test_error_message_never_contains_response_body():
    router, _ = build(lambda *_: httpx.Response(400, json={"code": "bad", "message": "用户原话"}))
    with pytest.raises(ModelCallError) as e:
        await router.chat([], FAST, purpose="test")
    assert "用户原话" not in str(e.value)


async def test_rerank_fills_missing_candidates_without_score():
    results = [{"index": 2, "relevance_score": 0.9}, {"index": 9, "relevance_score": 1}, {"index": 2, "relevance_score": 0}]
    router, _ = build(lambda *_: httpx.Response(200, json={"output": {"results": results}}))
    assert await router.rerank("q", ["a", "b", "c"], 2) == [RerankHit(2, 0.9), RerankHit(0, None)]


async def test_rerank_degrades_to_plain_truncation():
    router, _ = build(lambda *_: httpx.Response(500))
    assert await router.rerank("q", ["a", "b", "c"], 2) == [RerankHit(0, None), RerankHit(1, None)]


def test_breaker_allows_one_probe_after_cooldown():
    now = [0.0]
    board = HealthBoard(SETTINGS.selection, clock=lambda: now[0])
    board.fail("m")
    board.succeed("m")
    board.fail("m")
    assert board.try_enter("m")
    board.fail("m")
    assert not board.try_enter("m")
    now[0] = 31
    assert board.try_enter("m") and not board.try_enter("m")
    # 被取消的试探要把名额还回来，否则永远不再试
    board.leave("m")
    assert board.try_enter("m")
    board.fail("m")
    assert not board.try_enter("m")
