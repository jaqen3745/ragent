"""假的外部服务。返回的内容和录制 Java 基线时用的一样。"""

import hashlib
import json
import uuid
from types import SimpleNamespace

import httpx

from ragent_ingest.parsers import registry
from ragent_ingest.parsers.blocks import Asset
from tests.ingest.baseline import FILES


async def describe(data: bytes, mime: str) -> str:
    return f"  图片内容：{mime}\n\n第二段描述。\n"


def asset_name(monkeypatch) -> None:
    """图片按内容摘要命名，才能和 Java 对上；录制时超过 5000 字节的 PNG 统一叫 large。"""
    def named(key: str, mime: str, data: bytes) -> Asset:
        extension = key.rpartition(".")[2]
        large = extension == "png" and len(data) > 5000
        return Asset(f"{'large' if large else hashlib.sha256(data).hexdigest()[:12]}.{extension}", mime, data)

    monkeypatch.setattr(registry, "Asset", named)
    monkeypatch.setattr(registry, "uuid", SimpleNamespace(uuid4=uuid.uuid4))


class FakeMineru:
    """第一次查询说还在跑，第二次给结果。replies 可以改掉某个地址的回复。"""

    def __init__(self, **replies):
        self.requests: list[dict] = []
        self.replies = replies
        self._polls = 0

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path, body = request.url.path, request.content
        content_type = request.headers.get("Content-Type")
        self.requests.append({
            "method": request.method, "path": path, "authorization": request.headers.get("Authorization"),
            # httpx 不带字符集，JSON 本来就固定是 UTF-8
            "contentType": "application/json; charset=utf-8" if content_type == "application/json" else content_type,
            "body": json.loads(body) if path.startswith("/api/") and body else f"{len(body)} bytes",
        })
        if path == "/result.zip":
            return httpx.Response(200, content=self.replies.get("zip", (FILES / "mineru-result.zip").read_bytes()))
        if path.startswith("/upload/"):
            return httpx.Response(self.replies.get("upload", 200))
        if path.endswith("/file-urls/batch"):
            data = {"batch_id": "batch-1", "file_urls": ["http://mineru.test/upload/1"]}
            return httpx.Response(200, json=self.replies.get("apply", {"code": 0, "data": data}))
        self._polls += 1
        done = {"state": "done", "full_zip_url": "http://mineru.test/result.zip"}
        states = self.replies.get("states", [{"state": "running"}, done])
        state = states[min(self._polls, len(states)) - 1]
        return state if isinstance(state, httpx.Response) else httpx.Response(200, json={"code": 0, "data": {"extract_result": [state]}})
