"""从 Java 接口走完整的入库流程，查数据库核对。要先起好 Java、入库服务和假模型，见 README。"""

import asyncio
import json
import os
import time
import uuid

import httpx
import psycopg
import pytest

from ragent_agent.config import load_settings
from tests.ingest.baseline import FILES, FIXTURES
from tests.support.ingest_models import FAIL, vector

JAVA = os.environ.get("RAGENT_INGEST_JAVA_URL")
FAKES = os.environ.get("RAGENT_INGEST_FAKES_URL", "http://127.0.0.1:18081")

pytestmark = pytest.mark.skipif(not JAVA, reason="没有设置 RAGENT_INGEST_JAVA_URL")


class Knowledge:
    """一个临时知识库，和查库的办法。"""

    def __init__(self, client: httpx.AsyncClient, db: psycopg.AsyncConnection, dimension: int):
        self.client = client
        self.db = db
        self.dimension = dimension
        self.id = ""

    async def call(self, method: str, path: str, **options):
        body = (await self.client.request(method, "/api/ragent" + path, **options)).json()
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
            if status not in ("running", "pending"):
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
        await kb.fake(failures=0, delay=0, mineru_stuck=False)
        yield kb
        await kb.fake(failures=0, delay=0, mineru_stuck=False)


async def test_ingest_and_ingest_again(kb):
    doc = await kb.upload("merchant-manual.md", (FIXTURES / "documents/merchant-manual.md").read_bytes())
    assert await kb.chunk(doc) == "success"
    first = await kb.chunks(doc)
    status, count, error, parse, embed = await kb.last_log(doc)
    assert (status, count, error) == ("success", len(first), None) and parse >= 0 and embed > 0
    await kb.check_vectors(doc)
    # 换参数重新分块，旧的要全部换掉
    await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={
        "docName": "merchant-manual.md", "processMode": "chunk", "ingestionSpec": json.dumps({"maxChars": 300, "overlapChars": 40}),
    })
    assert await kb.chunk(doc) == "success"
    second = await kb.chunks(doc)
    assert len(second) > len(first) and not {item[0] for item in first} & {item[0] for item in second}
    await kb.check_vectors(doc)


async def test_images_can_be_opened(kb):
    doc = await kb.upload("office.docx", (FILES / "office.docx").read_bytes())
    assert await kb.chunk(doc) == "success"
    [[content, metadata]] = await kb.rows("SELECT content, metadata FROM t_knowledge_vector WHERE metadata->>'doc_id' = %s", doc)
    urls = [asset["url"] for asset in metadata["assets"] if asset["url"].startswith("http://")]
    assert len(urls) >= 3
    async with httpx.AsyncClient() as client:
        for url in urls:
            if "example.com" not in url:
                assert url in content
                response = await client.get(url)
                assert response.status_code == 200 and response.headers["content-type"].startswith("image/")


async def test_editing_chunks_keeps_vectors_in_step(kb):
    doc = await kb.upload("a.md", "# 规则\n\n" + "退款需要三个工作日到账。" * 60, {"maxChars": 200, "overlapChars": 20, "toleranceFactor": 1})
    await kb.chunk(doc)
    ids = [item[0] for item in await kb.chunks(doc)]
    path = f"/knowledge-base/docs/{doc}/chunks"
    await kb.call("PUT", f"{path}/{ids[0]}", json={"content": "改过的正文"})
    created = await kb.call("POST", path, json={"content": "手工新增的分块"})
    chunks = await kb.chunks(doc)
    assert chunks[0][1:3] == ("改过的正文", "改过的正文") and chunks[-1][0] == created["id"]
    await kb.check_vectors(doc)
    # 停用一个，再改它：不能让停用的内容被检索到
    await kb.call("PATCH", f"{path}/{ids[1]}/enable", params={"value": "false"})
    await kb.call("PUT", f"{path}/{ids[1]}", json={"content": "停用时改的"})
    await kb.check_vectors(doc)
    await kb.call("PATCH", f"{path}/{ids[1]}/enable", params={"value": "true"})
    await kb.call("PATCH", f"{path}/batch-enable", params={"value": "false"}, json={"chunkIds": ids[:3]})
    await kb.check_vectors(doc)
    await kb.call("PATCH", f"{path}/batch-enable", params={"value": "true"}, json={"chunkIds": ids[:3]})
    await kb.call("DELETE", f"{path}/{ids[2]}")
    await kb.check_vectors(doc)
    [[count]] = await kb.rows("SELECT chunk_count FROM t_knowledge_document WHERE id = %s", doc)
    assert count == len(ids)


async def test_disabling_a_document_removes_its_vectors(kb):
    doc = await kb.upload("excel.xlsx", (FILES / "excel-large.xlsx").read_bytes())
    await kb.chunk(doc)
    before = await kb.vectors(doc)
    await kb.call("PATCH", f"/knowledge-base/docs/{doc}/enable", params={"value": "false"})
    assert await kb.vectors(doc) == {}
    await kb.call("PATCH", f"/knowledge-base/docs/{doc}/enable", params={"value": "true"})
    # 表格的向量文本和正文不同，重新算出来的要和入库时一样
    assert await kb.vectors(doc) == before
    await kb.call("DELETE", f"/knowledge-base/docs/{doc}")
    assert await kb.vectors(doc) == {} and await kb.chunks(doc) == []


async def test_a_failed_edit_changes_nothing(kb):
    doc = await kb.upload("a.md", "# 标题\n\n正文")
    await kb.chunk(doc)
    before = await kb.chunks(doc)
    path = f"/knowledge-base/docs/{doc}/chunks"
    with pytest.raises(AssertionError, match="向量化失败"):
        await kb.call("PUT", f"{path}/{before[0][0]}", json={"content": f"新内容{FAIL}"})
    with pytest.raises(AssertionError, match="向量化失败"):
        await kb.call("POST", path, json={"content": f"新增{FAIL}"})
    assert await kb.chunks(doc) == before
    await kb.check_vectors(doc)


async def test_bad_files_fail_once_with_a_reason(kb):
    good = await kb.upload("a.xlsx", (FILES / "excel-large.xlsx").read_bytes())
    await kb.chunk(good)
    bad = await kb.upload("broken.xlsx", (FILES / "broken.xlsx").read_bytes())
    # 不重试，所以很快就有结果
    assert await kb.chunk(bad, 5) == "failed"
    status, _, error, _, _ = await kb.last_log(bad)
    assert status == "failed" and "打不开" in error


async def test_model_trouble_is_retried(kb):
    doc = await kb.upload("a.md", "# 标题\n\n正文")
    # 入库服务自己会试 4 次，第一轮全部失败，10 秒后任务表再来一轮
    await kb.fake(failures=4)
    assert await kb.chunk(doc, 60) == "success"
    logs = await kb.rows("SELECT status, error_message FROM t_knowledge_document_chunk_log WHERE doc_id = %s ORDER BY id", doc)
    assert [status for status, _ in logs] == ["failed", "success"] and "HTTP 429" in logs[0][1]
    await kb.check_vectors(doc)


async def save_pipeline(kb, name: str, *nodes: tuple, id: str = "") -> str:
    body = {"name": f"{name}{uuid.uuid4().hex[:8]}", "nodes": [
        {"nodeType": kind, "settings": settings, "condition": condition} for kind, settings, condition in nodes
    ]}
    return (await kb.call("PUT" if id else "POST", f"/ingestion/pipelines/{id}".rstrip("/"), json=body))["id"]


async def test_pipeline_from_configuration_to_chunks(kb):
    tasks = {"tasks": [{"type": kind} for kind in ("keywords", "summary", "questions", "metadata")]}
    rewrite = {"tasks": [{"type": "context_enhance"}, {"type": "keywords"}]}
    markdown = {"all": [{"field": "fileType", "operator": "eq", "value": "MARKDOWN"}]}
    pipeline = await save_pipeline(kb, "售后", ("parser", {"allowedTypes": ["MARKDOWN", "TEXT"]}, None), ("enhancer", rewrite, markdown),
                                   ("chunker", {"maxChars": 300, "overlapChars": 0}, None), ("enricher", tasks, None))
    text = "# 规则\n\n需要整理的内容。" + "退款三天到账。" * 200
    doc = await kb.upload("a.md", text, processMode="pipeline", pipelineId=pipeline)
    assert await kb.chunk(doc) == "success"
    chunks = await kb.chunks(doc)
    assert len(chunks) > 1 and "整理好了" in chunks[0][1]
    for _, content, embedded, _ in chunks:
        assert "关键词" not in content and "\n摘要：" in embedded and "\n问题：" in embedded and "\n文档关键词：" in embedded
    await kb.check_vectors(doc)
    [[metadata]] = await kb.rows("SELECT metadata FROM t_knowledge_vector WHERE id = %s", chunks[0][0])
    assert metadata["category"] == "测试" and metadata["source_file"] == "a.md" and metadata["doc_id"] == doc
    log = (await kb.call("GET", f"/knowledge-base/docs/{doc}/chunk-logs"))["records"][0]
    assert [step["name"] for step in log["steps"]] == ["parse", "enhance", "chunk", "enrich", "embed", "persist"]
    assert log["steps"][3]["sample"]["keywords"][1] == "测试" and log["pipelineName"].startswith("售后")

    # 停用再启用，加工过的向量文本不能丢
    before = await kb.vectors(doc)
    for value in ("false", "true"):
        await kb.call("PATCH", f"/knowledge-base/docs/{doc}/enable", params={"value": value})
    assert await kb.vectors(doc) == before

    # 条件不满足就跳过；改了通道，重新分块就按新的来
    pdf = {"all": [{"field": "fileType", "operator": "eq", "value": "PDF"}]}
    await save_pipeline(kb, "改过", ("enhancer", rewrite, pdf), id=pipeline)
    assert await kb.chunk(doc) == "success"
    log = (await kb.call("GET", f"/knowledge-base/docs/{doc}/chunk-logs"))["records"][0]
    assert [(step["name"], step["status"]) for step in log["steps"]][:3] == [("parse", "success"), ("enhance", "skipped"), ("chunk", "success")]
    assert "需要整理" in (await kb.chunks(doc))[0][1]


async def test_pipeline_problems_are_explained(kb):
    with pytest.raises(AssertionError, match="分块加工至少要选一项"):
        await save_pipeline(kb, "空", ("enricher", {"tasks": []}, None))
    with pytest.raises(AssertionError, match="没有配置或已停用"):
        await save_pipeline(kb, "错", ("enricher", {"modelId": "gone", "tasks": [{"type": "summary"}]}, None))
    with pytest.raises(AssertionError, match="overlapChars"):
        await save_pipeline(kb, "错", ("chunker", {"maxChars": 100, "overlapChars": 200}, None))
    pipeline = await save_pipeline(kb, "只收PDF", ("parser", {"allowedTypes": ["PDF"]}, None))
    doc = await kb.upload("a.md", "# 标题\n\n正文", processMode="pipeline", pipelineId=pipeline)
    assert await kb.chunk(doc, 5) == "failed"
    assert (await kb.last_log(doc))[2] == "数据通道只接受 PDF，这份文件是 MARKDOWN"
    await kb.call("DELETE", f"/ingestion/pipelines/{pipeline}")
    assert await kb.chunk(doc, 5) == "failed"
    assert "已被删除" in (await kb.last_log(doc))[2]


async def test_scheduled_refresh_replaces_the_content(kb):
    await kb.fake(remote="# 远程文档\n\n第一版。\n")
    doc = await kb.upload("", sourceType="url", sourceLocation=f"{FAKES}/remote/page.md", scheduleEnabled="true", scheduleCron="0 0 3 * * *")
    assert await kb.chunk(doc) == "success"
    assert "第一版" in (await kb.chunks(doc))[0][1]
    await kb.fake(remote="# 远程文档\n\n第二版。\n")
    await kb.db.execute("UPDATE t_knowledge_document_schedule SET next_run_time = now() - interval '1 second' WHERE doc_id = %s", (doc,))
    for _ in range(60):
        await asyncio.sleep(0.5)
        chunks = await kb.chunks(doc)
        if chunks and "第二版" in chunks[0][1]:
            break
    assert len(chunks) == 1 and "第二版" in chunks[0][1]
    assert await kb.finished(doc, 5) == "success"
    await kb.check_vectors(doc)
