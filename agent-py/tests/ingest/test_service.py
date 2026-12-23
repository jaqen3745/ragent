"""入库接口：返回的格式、失败时的说法、断开时停下来。"""

import asyncio
import base64
import json
from array import array

import httpx
import pytest

from ragent_agent.config import load_settings
from ragent_ingest import main, stream
from tests.ingest.baseline import FILES

DIMENSION = 4
TOKEN = {"Authorization": "Bearer secret"}


class Models:
    """假的模型服务：记下请求，向量的第一个数是文本长度。"""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.failures: list[httpx.Response] = []
        self.gate: asyncio.Event | None = None

    async def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.calls.append((request.url.path, body))
        if self.gate:
            await self.gate.wait()
        if self.failures:
            return self.failures.pop(0)
        if request.url.path.endswith("/embeddings"):
            data = [{"index": i, "embedding": [float(len(text)), 0, 0, 1]} for i, text in enumerate(body["input"])]
            # 供应商不保证顺序
            return httpx.Response(200, json={"data": data[::-1]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "图里写着退款流程"}}]})


@pytest.fixture
def models(monkeypatch):
    models = Models()
    client = httpx.AsyncClient
    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **_: client(transport=httpx.MockTransport(models.handle)))
    monkeypatch.setattr("ragent_agent.llm.router._RETRY_SECONDS", (0, 0))
    return models


@pytest.fixture
async def service(models):
    app = main.create_app(load_settings(env={
        "RAG_INGESTION_SERVICETOKEN": "secret", "RAG_DEFAULT_DIMENSION": str(DIMENSION), "BAILIAN_API_KEY": "k",
    }))
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(service):
    # models 已经换掉了 httpx.AsyncClient，这里要用原来的
    async with httpx._client.AsyncClient(transport=httpx.ASGITransport(service), base_url="http://test", headers=TOKEN) as client:
        yield client


def command(name: str, mime: str, **changes) -> dict:
    return {
        "documentId": "1", "fileName": name, "mimeType": mime, "assetBaseUrl": "http://assets/", "parseProfile": "fast",
        "budget": {"maxChars": 300, "overlapChars": 40, "rowsPerChunk": 5, "toleranceFactor": 3},
        "vector": {"model": "qwen-emb-8b", "dimension": DIMENSION},
    } | changes


async def ingest(client, name: str, mime: str, data: bytes | None = None, **changes) -> list[dict]:
    data = (FILES / name).read_bytes() if data is None else data
    request = json.dumps(command(name, mime, **changes), ensure_ascii=False)
    response = await client.post("/ingest/v1/documents", data={"request": request}, files={"file": ("f", data)})
    assert response.status_code == 200
    return [json.loads(line) for line in response.text.splitlines()]


def vector_of(text: str) -> list[float]:
    values = array("f")
    values.frombytes(base64.b64decode(text))
    return list(values)


async def test_returns_steps_then_chunks_in_order(client, models):
    lines = await ingest(client, "excel-large.xlsx", "application/vnd.ms-excel")
    assert [(line["name"], line["status"]) for line in lines if line["type"] == "step"] == [
        ("parse", "success"), ("chunk", "success"), ("embed", "success"),
    ]
    chunks = [line for line in lines if line["type"] == "chunk"]
    assert [item["index"] for item in chunks] == list(range(len(chunks)))
    assert lines[-1] == {"type": "done", "parser": "Excel", "chunkCount": len(chunks)}
    for item in chunks:
        # 顺序对不上的话，向量会安到别的块上
        assert vector_of(item["vector"])[0] == len(item["embeddingText"])
        assert item["metadata"] == {"sheet_name": "商品", "source_file": "excel-large.xlsx"}
    batches = [len(body["input"]) for path, body in models.calls if path.endswith("/embeddings")]
    assert max(batches) == 10 and sum(batches) == len(chunks)


async def test_image_goes_back_to_java_for_storage(client, models):
    lines = await ingest(client, "chart.svg", "image/svg+xml")
    asset = next(line for line in lines if line["type"] == "asset")
    chunk = next(line for line in lines if line["type"] == "chunk")
    assert base64.b64decode(asset["data"]).startswith(b"\x89PNG") and asset["mime"] == "image/png"
    assert chunk["content"] == f"图里写着退款流程\n\n![chart](http://assets/{asset['key']})"
    assert chunk["embeddingText"] == "图里写着退款流程"
    assert chunk["metadata"]["assets"] == [{"url": f"http://assets/{asset['key']}", "mime": "image/png"}]
    _, body = models.calls[0]
    assert body["max_tokens"] == 4096 and body["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


@pytest.mark.parametrize(("name", "mime", "data", "message"), [
    ("empty.txt", "text/plain", b"", "文件内容为空"),
    ("blank.md", "text/markdown", None, "没有可以入库的文字"),
    ("broken.xlsx", "application/vnd.ms-excel", None, "可能已损坏"),
    ("photo.webp", "image/webp", None, "不支持的文件类型"),
    ("office.docx", "application/msword", None, "没有配置 MINERU_API_KEY"),
    ("page.xml", "application/xml", b"<a>", "XML 格式不正确"),
])
async def test_file_problems_are_not_retried(client, name, mime, data, message):
    lines = await ingest(client, name, mime, data)
    assert lines[-1]["type"] == "error" and lines[-1]["code"] == "A000001" and message in lines[-1]["message"]


async def test_embedding_retries_then_reports_a_service_error(client, models):
    models.failures = [httpx.Response(429), httpx.Response(500)]
    assert (await ingest(client, "syntax.md", "text/markdown"))[-1]["type"] == "done"
    models.failures = [httpx.Response(429)] * 3
    lines = await ingest(client, "syntax.md", "text/markdown")
    assert lines[-2]["name"] == "embed" and lines[-2]["status"] == "failed"
    assert lines[-1]["code"] == "B000001" and "HTTP 429" in lines[-1]["message"]
    # 上次失败不影响下一份文档
    assert (await ingest(client, "syntax.md", "text/markdown"))[-1]["type"] == "done"


async def test_bad_key_is_not_retried(client, models):
    models.failures = [httpx.Response(401)]
    lines = await ingest(client, "syntax.md", "text/markdown")
    assert "HTTP 401" in lines[-1]["message"] and len(models.calls) == 1


async def test_wrong_dimension_names_the_model(client):
    lines = await ingest(client, "syntax.md", "text/markdown", vector={"model": "qwen-emb-8b", "dimension": 8})
    assert "输出 4 维，但数据库要求 8 维" in lines[-1]["message"]


async def test_embeds_plain_texts(client):
    body = {"vector": {"model": "qwen-emb-8b", "dimension": DIMENSION}, "texts": ["甲", "乙乙"]}
    result = (await client.post("/ingest/v1/embeddings", json=body)).json()
    assert [vector_of(vector)[0] for vector in result["data"]["vectors"]] == [1, 2]


async def test_rejects_a_wrong_token(client):
    body = {"vector": {"model": "qwen-emb-8b", "dimension": DIMENSION}, "texts": ["甲"]}
    result = (await client.post("/ingest/v1/embeddings", json=body, headers={"Authorization": "Bearer x"})).json()
    assert result["code"] == "B000001" and "口令不对" in result["message"]


async def test_bad_parameters_say_which(client):
    lines = await ingest(client, "syntax.md", "text/markdown", budget={"maxChars": 0, "overlapChars": 0, "rowsPerChunk": 1})
    assert lines[0]["code"] == "A000001" and "块大小" in lines[0]["message"]


async def test_pings_while_the_model_is_slow(client, models, monkeypatch):
    monkeypatch.setattr(stream, "PING_SECONDS", 0.05)
    models.gate = asyncio.Event()
    asyncio.get_running_loop().call_later(0.3, models.gate.set)
    lines = await ingest(client, "syntax.md", "text/markdown")
    assert sum(line["type"] == "ping" for line in lines) >= 3 and lines[-1]["type"] == "done"


async def test_stops_when_java_disconnects(service, models):
    models.gate = asyncio.Event()
    gone, sent = asyncio.Event(), []
    boundary = "b"
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="request"\r\n\r\n{json.dumps(command("a.md", "text/markdown"))}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="f"\r\n\r\n# 标题\n\n正文\r\n--{boundary}--\r\n'
    ).encode()
    messages = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        if messages:
            return messages.pop()
        await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    headers = [(b"authorization", b"Bearer secret"), (b"content-type", f"multipart/form-data; boundary={boundary}".encode())]
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}, "http_version": "1.1", "method": "POST", "query_string": b"",
             "path": "/ingest/v1/documents", "raw_path": b"", "headers": headers, "scheme": "http", "server": ("test", 80)}
    request = asyncio.create_task(service(scope, receive, send))
    while not models.calls:
        await asyncio.sleep(0.01)
    gone.set()
    # 模型一直没有返回，但请求很快就结束了
    await asyncio.wait_for(request, 1)
    assert not any(b'"done"' in message.get("body", b"") for message in sent)
