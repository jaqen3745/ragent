"""通过 Java 接口操作一个临时知识库，查数据库核对。"""

import asyncio
import json
import os
import time
import uuid
from dataclasses import asdict

import httpx
import psycopg
import pytest

from ragent_agent.config import load_settings
from tests.support.ingest_models import Control, vector

JAVA = os.environ.get("RAGENT_INGEST_JAVA_URL")
FAKES = os.environ.get("RAGENT_INGEST_FAKES_URL", "http://127.0.0.1:18081")

class Knowledge:
    """一个临时知识库，和查库的办法。"""

    def __init__(self, client: httpx.AsyncClient, db: psycopg.AsyncConnection, dimension: int):
        self.client = client
        self.db = db
        self.dimension = dimension
        self.id = ""

    async def call(self, method: str, path: str, **options):
        response = await self.client.request(method, "/api/ragent" + path, **options)
        if not response.content:  # 意图树的修改接口，成功时什么都不返回
            return None
        body = response.json()
        if body["code"] != "0":
            raise AssertionError(body["message"])
        return body.get("data")

    async def rows(self, sql: str, *args) -> list[tuple]:
        return await (await self.db.execute(sql, args)).fetchall()

    async def upload(self, name: str, data: bytes | str = b"", spec: dict | None = None, **fields) -> str:
        form = {"sourceType": "file", "processMode": "chunk"} | fields
        if spec:
            form["ingestionSpec"] = json.dumps(spec)
        # 没有文件也要用 multipart 提交
        files = {key: (None, value) for key, value in form.items()}
        if form["sourceType"] == "file":
            files["file"] = (name, data.encode() if isinstance(data, str) else data)
        return (await self.call("POST", f"/knowledge-base/{self.id}/docs/upload", files=files))["id"]

    async def chunk(self, doc: str, seconds: float = 40) -> str:
        """开始分块并等它结束，返回文档状态。"""
        await self.call("POST", f"/knowledge-base/docs/{doc}/chunk")
        return await self.finished(doc, seconds)

    async def finished(self, doc: str, seconds: float) -> str:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            [[status]] = await self.rows("SELECT status FROM t_knowledge_document WHERE id = %s", doc)
            # 先改文档状态，再写日志，最后才销掉任务，三步都做完才算结束
            busy = await self.rows("SELECT 1 FROM t_knowledge_task WHERE biz_id = %s AND status <> 'failed'", doc)
            if status not in ("running", "pending") and not busy:
                return status
            await asyncio.sleep(0.2)
        raise AssertionError(f"{seconds} 秒没有结束，文档停在 {status}")

    async def chunks(self, doc: str) -> list[tuple]:
        return await self.rows("SELECT id, content, embedding_text, enabled FROM t_knowledge_chunk "
                               "WHERE doc_id = %s AND deleted = 0 ORDER BY chunk_index", doc)

    async def vectors(self, doc: str) -> dict[str, str]:
        return dict(await self.rows("SELECT id, embedding::text FROM t_knowledge_vector WHERE metadata->>'doc_id' = %s", doc))

    async def check_vectors(self, doc: str) -> None:
        """启用的分块都有向量，而且是按它自己的文本算的；停用的没有。"""
        vectors = await self.vectors(doc)
        chunks = [item for item in await self.chunks(doc) if item[3]]
        assert vectors.keys() == {item[0] for item in chunks}
        for id, _, text, _ in chunks:
            assert json.loads(vectors[id]) == pytest.approx(vector(text, self.dimension), abs=1e-5)

    async def last_log(self, doc: str) -> tuple:
        rows = await self.rows("SELECT status, chunk_count, error_message, extract_duration, embed_duration FROM "
                               "t_knowledge_document_chunk_log WHERE doc_id = %s ORDER BY id DESC LIMIT 1", doc)
        return rows[0]

    async def fake(self, **changes) -> dict:
        async with httpx.AsyncClient() as client:
            return (await client.post(f"{FAKES}/control", json=changes)).json()


@pytest.fixture
async def kb():
    settings = load_settings()
    async with (
        httpx.AsyncClient(base_url=JAVA, timeout=60) as client,
        await psycopg.AsyncConnection.connect(**settings.pg_params, autocommit=True) as db,
    ):
        kb = Knowledge(client, db, int(settings.get("rag.default.dimension")))
        login = await kb.call("POST", "/auth/login", json={"username": "admin", "password": "admin"})
        client.headers["Authorization"] = login["token"]
        name = f"flow{uuid.uuid4().hex[:10]}"
        body = {"name": name, "collectionName": name, "embeddingModel": settings.ai.embedding.default_model}
        await kb.call("POST", "/knowledge-base", json=body)
        [[kb.id]] = await kb.rows("SELECT id FROM t_knowledge_base WHERE collection_name = %s", name)
        await kb.fake(**asdict(Control()))
        yield kb
        await kb.fake(**asdict(Control()))
