"""假的 DeepSeek 接口：按提问里的关键字返回固定内容，并按 DeepSeek 的规则校验历史消息。

用法：python tests/stub_model.py 端口
"""

import asyncio
import json
import sys

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
LONG_TEXT = [f"第{i}段。" for i in range(80)]
TICKET = ("submit_ticket", {"title": "电脑蓝屏"})
ORDER = ("query_order", {"order_no": "42"})
SLOW = ("slow_export", {})


def plan(messages: list[dict]) -> tuple[list, list[str]]:
    """返回 (工具调用, 文本分片)。"""
    last_user = max(i for i, m in enumerate(messages) if m["role"] == "user")
    if any(m["role"] == "tool" for m in messages[last_user:]):
        return [], ["已经", "处理完", "。"]
    text = messages[last_user]["content"]
    if "同时" in text:
        return [ORDER, TICKET], []
    if "工单" in text and "提交" in text:
        return [TICKET], []
    if "导出" in text and "刚才" not in text:
        return [SLOW], []
    if "长文" in text and "刚才" not in text:
        return [], LONG_TEXT
    return [], ["好的", "。"]


def violation(body: dict) -> str | None:
    messages = body["messages"]
    for i, message in enumerate(messages):
        calls = message.get("tool_calls") or []
        if not calls:
            continue
        if not message.get("reasoning_content"):
            return "The `reasoning_content` in the thinking mode must be passed back to the API."
        answered = set()
        for follow in messages[i + 1:]:
            if follow["role"] != "tool":
                break
            answered.add(follow["tool_call_id"])
        if {c["id"] for c in calls} != answered:
            return "An assistant message with 'tool_calls' must be followed by tool messages."
    return None


@app.post("/{prefix:path}/chat/completions")
async def chat(prefix: str, request: Request):
    body = await request.json()
    if problem := violation(body):
        return JSONResponse({"error": {"message": problem, "type": "invalid_request_error"}}, 400)
    tools, texts = plan(body["messages"])
    seq = len(body["messages"])
    calls = [
        {"index": i, "id": f"call_{seq}_{i}", "type": "function",
         "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
        for i, (name, args) in enumerate(tools)
    ]

    async def stream():
        def chunk(delta, finish=None):
            data = {"id": f"stub-{seq}", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

        for piece in ("先想", "一想"):
            yield chunk({"role": "assistant", "reasoning_content": piece})
        for call in calls:
            yield chunk({"tool_calls": [call]})
        for piece in texts:
            await asyncio.sleep(0.02)
            yield chunk({"content": piece})
        yield chunk({}, "tool_calls" if calls else "stop")
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
