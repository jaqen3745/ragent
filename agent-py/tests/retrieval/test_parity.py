"""检索结果和 Java 基线逐条比对。改写、意图、向量、精排都是回放，请求有出入会命中不了。

要 PostgreSQL 快照和测试用模型服务：scripts/infra.sh up/restore/model，再设 RAGENT_MODEL_URL。
"""

import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest
from psycopg_pool import AsyncConnectionPool

from ragent_agent.config import load_settings
from ragent_agent.llm.router import ModelRouter
from ragent_agent.retrieval.engine import RetrievalEngine
from ragent_agent.retrieval.facade import KnowledgeSearch
from ragent_agent.retrieval.intent import classify_all
from ragent_agent.retrieval.repository import KIND_KB, RetrievalRepository
from ragent_agent.retrieval.settings import RetrievalSettings

BASELINE = json.loads((Path(__file__).parents[1] / "fixtures/java/retrieval.json").read_text(encoding="utf-8"))
MODEL_URL = os.environ.get("RAGENT_MODEL_URL")

pytestmark = pytest.mark.skipif(not MODEL_URL, reason="没有设置 RAGENT_MODEL_URL")


async def collect() -> dict:
    settings = load_settings(env={**os.environ, "AI_PROVIDERS_BAILIAN_URL": MODEL_URL, "BAILIAN_API_KEY": "stub"})
    options = RetrievalSettings.from_config(settings)
    out = {}
    async with (
        AsyncConnectionPool(kwargs=settings.pg_params, min_size=1, max_size=8, open=False) as pool,
        httpx.AsyncClient() as http,
    ):
        await http.get(f"{MODEL_URL}/_requests")
        repository, router = RetrievalRepository(pool), ModelRouter(settings.ai, http)
        search = KnowledgeSearch(repository, router, options)
        engine = RetrievalEngine(repository, router, options)
        for case in BASELINE:
            question = case["question"]
            text = await search.search(question)
            leaves, _ = await repository.intent_leaves(KIND_KB)
            subs = await classify_all(router, (await search.rewrite(question)).sub_questions, leaves)
            evidence = await engine.retrieve(subs)
            requests = (await http.get(f"{MODEL_URL}/_requests")).json()
            out[question] = {
                "text": text,
                "subs": [s.text for s in subs],
                "leaf_ids": [s.intents[0].node.id if s.intents else None for s in subs],
                "chunk_ids": {c.id for e in evidence for c in e.chunks},
                "missed": [r["kind"] for r in requests if r.get("miss")],
            }
    return out


@pytest.fixture(scope="module")
def actual() -> dict:
    return asyncio.run(collect())


@pytest.mark.parametrize("case", BASELINE, ids=[c["question"][:20] for c in BASELINE])
def test_same_as_java(actual, case):
    mine, java = actual[case["question"]], case["eval"]
    assert mine["missed"] == [], "发给模型的请求和 Java 不一样"
    assert mine["subs"] == java["subIntents"]
    assert mine["leaf_ids"] == java["intentLeafIds"]
    assert mine["chunk_ids"] == set(java["retrievedChunkIds"])
    assert mine["text"] == case["result"]
