"""测试用的模型服务，Java 和 Python 都指向它。

- 主对话模型：按 scripts.py 的固定脚本回复。
- 输入审核：按脚本放行或拦截。
- 改写、意图、向量、精排：首次转发给真实供应商并存进缓存，之后按请求内容回放。
  Python 发出的请求和 Java 有任何不同都会命中不了，等于顺带校验了提示词和参数。

用法：python -m tests.support.model_server 端口 [--record]
"""

import argparse
import asyncio
import gzip
import hashlib
import json
import os
import re
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from tests.support.scripts import GUARD_REPLIES, SLOW_QUERY, Reply, scenario_for

CACHE = Path(__file__).parents[1] / "fixtures" / "model_cache.jsonl"
UPSTREAM = "https://dashscope.aliyuncs.com"
CHAT_PATH = "compatible-mode/v1/chat/completions"
SLOW_SECONDS = 8


class ModelServer:
    def __init__(self, record: bool):
        self.record = record
        self.main_model = os.environ["RAGENT_ANSWER_MODEL"]
        self.requests: list[dict] = []
        self.spans: list[dict] = []
        self.cache: dict[str, dict] = {}
        if CACHE.exists():
            for line in CACHE.read_text(encoding="utf-8").splitlines():
                item = json.loads(line)
                self.cache[item["key"]] = item["response"]

    async def handle(self, path: str, request: Request):
        body = await request.json()
        kind = self.classify(path, body)
        self.requests.append({"kind": kind, "body": body})
        if kind == "main":
            return self.main(body)
        if kind == "guard":
            question = json.loads(body["messages"][-1]["content"])["current_request"]
            return JSONResponse(completion(body["model"], GUARD_REPLIES.get(question, '{"risks":[]}')))
        if kind == "aux":
            # 记忆裁决、摘要：和主对话同一个模型，但不带工具
            return JSONResponse(completion(body["model"], '{"decisions":[],"explanation":"没有值得长期记住的内容"}'))
        if SLOW_QUERY in json.dumps(body, ensure_ascii=False):
            await asyncio.sleep(SLOW_SECONDS)
        return await self.replay(path, body, kind)

    def classify(self, path: str, body: dict) -> str:
        if path != CHAT_PATH:
            return "embedding" if path.endswith("embeddings") else "rerank"
        if body["model"] == self.main_model:
            return "main" if body.get("stream") else "aux"
        return "guard" if "输入审核员" in body["messages"][0]["content"] else "llm"

    async def replay(self, path: str, body: dict, kind: str):
        key = cache_key(path, body)
        if key not in self.cache:
            if not self.record:
                print(f"缓存未命中 {kind}: {json.dumps(body, ensure_ascii=False)[:2000]}", flush=True)
                self.requests[-1]["miss"] = True
                return JSONResponse({"error": {"message": f"没有录制过的 {kind} 请求"}}, 500)
            async with httpx.AsyncClient(timeout=60) as client:
                headers = {"Authorization": f"Bearer {os.environ['BAILIAN_API_KEY']}"}
                response = await client.post(f"{UPSTREAM}/{path}", json=body, headers=headers)
            if response.status_code != 200:
                return JSONResponse(response.json(), response.status_code)
            self.cache[key] = response.json()
            with CACHE.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"key": key, "kind": kind, "response": self.cache[key]}, ensure_ascii=False) + "\n")
        return JSONResponse(self.cache[key])

    def main(self, body: dict):
        messages = body["messages"]
        asked = [i for i, m in enumerate(messages) if m["role"] == "user" and scenario_for(text_of(m))]
        if not asked:
            return JSONResponse({"error": {"message": "没有对应的脚本"}}, 400)
        scenario = scenario_for(text_of(messages[asked[-1]]))
        step = sum(m["role"] == "assistant" for m in messages[asked[-1]:])
        reply = scenario.replies[min(step, len(scenario.replies) - 1)]
        if reply.fault == "http_500":
            return JSONResponse({"error": {"message": "upstream broken", "type": "server_error"}}, 500)
        return StreamingResponse(self.stream(body, reply, step), media_type="text/event-stream")

    async def stream(self, body: dict, reply: Reply, step: int):
        def chunk(delta: dict, finish: str | None = None, usage: dict | None = None) -> str:
            data = {"id": f"script-{step}", "object": "chat.completion.chunk", "created": 1, "model": body["model"],
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            if usage:
                data["usage"] = usage
            return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

        yield chunk({"role": "assistant", "content": None, "reasoning_content": ""})
        for piece in reply.thinking:
            await asyncio.sleep(reply.delay)
            yield chunk({"content": None, "reasoning_content": piece})
        for piece in reply.text:
            await asyncio.sleep(reply.delay)
            yield chunk({"content": piece})
        for i, call in enumerate(reply.calls):
            await asyncio.sleep(reply.delay)
            arguments = json.dumps(call.args, ensure_ascii=False)
            head = {"index": i, "id": f"call_{step}_{i}", "type": "function", "function": {"name": call.name, "arguments": ""}}
            yield chunk({"tool_calls": [head]})
            # 参数分两片发，真实接口也是这样
            for part in (arguments[: len(arguments) // 2], arguments[len(arguments) // 2:]):
                yield chunk({"tool_calls": [{"index": i, "function": {"arguments": part}}]})
        if reply.fault == "cut":
            return
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
        yield chunk({}, "tool_calls" if reply.calls else "stop", usage)
        yield "data: [DONE]\n\n"


_INTENT_BLOCKS = re.compile(r"(?:- id=.+(?:\n  .+)*(?:\n\n)?)+")


def cache_key(path: str, body: dict) -> str:
    """意图节点在提示词里的先后，Java 取决于 HashMap，Python 按配置的顺序。内容一样就算同一个请求。"""
    text = json.dumps([path, body], sort_keys=True, ensure_ascii=False)
    if body.get("messages") and body["messages"][0]["role"] == "system":
        first = body["messages"][0] | {"content": _INTENT_BLOCKS.sub(_sort_blocks, body["messages"][0]["content"])}
        text = json.dumps([path, body | {"messages": [first, *body["messages"][1:]]}], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _sort_blocks(match: re.Match[str]) -> str:
    return "\n\n".join(sorted(match.group().strip().split("\n\n")))


def decode_spans(raw: bytes) -> list[dict]:
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    message = ExportTraceServiceRequest.FromString(raw)
    return [
        {
            "name": span.name, "trace": span.trace_id.hex(), "id": span.span_id.hex(),
            "parent": span.parent_span_id.hex() or None, "error": span.status.code == 2,
            "ms": (span.end_time_unix_nano - span.start_time_unix_nano) // 1_000_000,
            "attributes": {a.key: getattr(a.value, a.value.WhichOneof("value") or "string_value") for a in span.attributes
                           if a.value.WhichOneof("value") != "array_value"},
        }
        for resource in message.resource_spans for scope in resource.scope_spans for span in scope.spans
    ]


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content)
    return content or ""


def completion(model: str, text: str) -> dict:
    return {
        "id": "script", "object": "chat.completion", "created": 1, "model": model,
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def create_app(record: bool) -> FastAPI:
    server = ModelServer(record)
    app = FastAPI()

    @app.get("/_requests")
    async def take_requests():
        """取走并清空到目前为止收到的请求。"""
        taken, server.requests = server.requests, []
        return taken

    @app.post("/otel/v1/traces")
    async def receive_spans(request: Request):
        """假的 Langfuse，只收 OTLP。"""
        raw = await request.body()
        if request.headers.get("content-encoding") == "gzip":
            raw = gzip.decompress(raw)
        server.spans += decode_spans(raw)
        return JSONResponse({})

    @app.get("/_spans")
    async def take_spans():
        taken, server.spans = server.spans, []
        return taken

    @app.post("/{path:path}")
    async def post(path: str, request: Request):
        return await server.handle(path, request)

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("--record", action="store_true")
    options = parser.parse_args()
    uvicorn.run(create_app(options.record), host="127.0.0.1", port=options.port, log_level="warning")
