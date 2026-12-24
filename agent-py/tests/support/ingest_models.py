"""入库用的假服务：向量、图片识别、加工用的对话、MinerU。同样的输入永远返回同样的结果，新旧版本才能逐行对比。

用法：python -m tests.support.ingest_models 端口

文档里写“【让向量失败】”“【让向量卡住】”可以触发故障；POST /control 改全局行为，见 Control。
"""

import asyncio
import hashlib
import os
import sys
from dataclasses import dataclass, field

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from tests.ingest.baseline import FILES

FAIL, HANG = "【让向量失败】", "【让向量卡住】"


@dataclass
class Control:
    # 接下来几次模型请求返回这个状态码
    failures: int = 0
    status: int = 429
    # 每次模型请求先等多久
    delay: float = 0
    # MinerU 一直说还在跑
    mineru_stuck: bool = False
    # /remote/ 下的文件内容和源站声称的类型，测网址导入和定时刷新。pages 里单独指定的、样例文件里有的，用它们自己的内容
    remote: str = "# 远程文档\n\n第一版。\n"
    remote_type: str = "text/markdown"
    pages: dict[str, str] = field(default_factory=dict)
    # 接下来几次抓取返回这个状态码；每次抓取先等多久
    remote_failures: int = 0
    remote_status: int = 500
    remote_delay: float = 0


def vector(text: str, dimension: int) -> list[float]:
    seed = [round(byte / 255, 4) for byte in hashlib.sha256(text.encode()).digest()]
    return (seed * (dimension // 32 + 1))[:dimension]


def create_app(port: int) -> FastAPI:
    app = FastAPI()
    control = Control()
    polls: dict[str, int] = {}
    counts = {"embeddings": 0, "texts": 0, "chat": 0, "mineru": 0}
    base = f"http://127.0.0.1:{port}"

    @app.post("/control")
    async def change(request: Request):
        for key, value in (await request.json()).items():
            setattr(control, key, value)
        return counts

    async def trouble() -> Response | None:
        await asyncio.sleep(control.delay)
        if control.failures > 0:
            control.failures -= 1
            return JSONResponse({"error": {"code": "test", "message": "故意失败"}}, control.status)
        return None

    @app.post("/compatible-mode/v1/embeddings")
    async def embeddings(request: Request):
        body = await request.json()
        texts = body["input"]
        counts["embeddings"] += 1
        counts["texts"] += len(texts)
        if failure := await trouble():
            return failure
        if any(HANG in text for text in texts):
            await asyncio.sleep(600)
        if len(texts) > 10 or any(FAIL in text for text in texts):
            return JSONResponse({"error": {"code": "InvalidParameter", "message": "故意失败"}}, 400)
        data = [{"index": i, "embedding": vector(text, body["dimensions"])} for i, text in enumerate(texts)]
        return {"data": data, "usage": {"total_tokens": 1}}

    @app.post("/compatible-mode/v1/chat/completions")
    async def chat(request: Request):
        body = await request.json()
        counts["chat"] += 1
        if failure := await trouble():
            return failure
        content = body["messages"][-1]["content"]
        text = "图片内容：退款流程。\n\n第二段描述。" if isinstance(content, list) else reply(body["messages"][0]["content"], content)
        return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}

    @app.post("/api/v4/file-urls/batch")
    async def apply(request: Request):
        await request.json()
        counts["mineru"] += 1
        batch = f"batch-{counts['mineru']}"
        return {"code": 0, "data": {"batch_id": batch, "file_urls": [f"{base}/upload/{batch}"]}}

    @app.put("/upload/{batch}")
    async def upload(batch: str, request: Request):
        await request.body()
        return Response()

    @app.get("/api/v4/extract-results/batch/{batch}")
    async def result(batch: str):
        polls[batch] = polls.get(batch, 0) + 1
        done = polls[batch] > 1 and not control.mineru_stuck
        item = {"state": "done", "full_zip_url": f"{base}/result.zip"} if done else {"state": "running"}
        return {"code": 0, "data": {"extract_result": [item]}}

    @app.get("/remote/{name}")
    async def remote(name: str):
        counts[f"remote/{name}"] = counts.get(f"remote/{name}", 0) + 1
        await asyncio.sleep(control.remote_delay)
        if control.remote_failures > 0:
            control.remote_failures -= 1
            return Response("故意失败", control.remote_status)
        if (FILES / name).is_file():
            return Response((FILES / name).read_bytes(), media_type="application/octet-stream")
        return Response(control.pages.get(name, control.remote), media_type=control.remote_type)

    @app.get("/result.zip")
    async def archive():
        return Response((FILES / "mineru-result.zip").read_bytes(), media_type="application/zip")

    return app


def reply(system: str, text: str) -> str:
    """加工用的提示词各有特点，按要求的格式回一个能认出来的结果。"""
    if "整理专家" in system:
        return text.replace("需要整理", "整理好了")
    if "关键词" in system:
        return f'```json\n["关键词{len(text)}", "测试"]\n```'
    if "问题" in system:
        return f'["这段有{len(text)}个字吗？"]'
    if "摘要" in system:
        return f"摘要：{text[:20].strip()}"
    if "JSON 对象" in system:
        return f'{{"length": {len(text)}, "category": "测试"}}'
    return text


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    uvicorn.run(create_app(int(sys.argv[1])), host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
