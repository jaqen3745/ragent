"""检索结果和录下的样本逐条比对。向量、精排都是回放，请求有出入会命中不了。

要 PostgreSQL 快照和测试用模型服务：scripts/infra.sh up/restore/model，再设 RAGENT_MODEL_URL。
"""

import asyncio
import os

import httpx
import pytest
from psycopg_pool import AsyncConnectionPool

from ragent_agent.config import load_settings
from ragent_agent.knowledge.repository import KnowledgeRepository
from ragent_agent.knowledge.space import KnowledgeSpace
from ragent_agent.llm.router import ModelRouter
from ragent_agent.retrieval.engine import RetrievalEngine
from ragent_agent.retrieval.render import render_evidence
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.retrieval.settings import RetrievalSettings
from tests.support import recorded

CASES = recorded.load("retrieval.json")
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
        space = KnowledgeSpace(KnowledgeRepository(pool), repository, RetrievalEngine(repository, router, options), router, options)
        for question in CASES:
            found = await space.search(question)
            requests = (await http.get(f"{MODEL_URL}/_requests")).json()
            out[question] = {
                "text": render_evidence(found.chunks, found.rules, include_doc_name=options.include_doc_name),
                "chunk_ids": [chunk.id for chunk in found.chunks],
                "missed": [r["kind"] for r in requests if r.get("miss")],
            }
    return out


@pytest.fixture(scope="module")
def actual() -> dict:
    return asyncio.run(collect())


@pytest.mark.parametrize("question", CASES, ids=lambda question: question[:20])
def test_same_as_recorded(actual, question):
    mine, scored = actual[question], CASES[question]["eval"]
    assert mine["missed"] == [], "发给模型的请求变了"
    # 评测接口看到的，和对话时用的是同一次检索
    assert mine["chunk_ids"] == scored["retrievedChunkIds"]
    recorded.check("retrieval.json", mine["text"], question, "result")
