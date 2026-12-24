"""假的外部服务。"""

import json

import httpx

from tests.ingest.baseline import FILES


async def describe(data: bytes, mime: str) -> str:
    return f"  图片内容：{mime}\n\n第二段描述。\n"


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
        self.requests.append({
            "method": request.method, "path": path, "authorization": request.headers.get("Authorization"),
            "contentType": request.headers.get("Content-Type"),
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
