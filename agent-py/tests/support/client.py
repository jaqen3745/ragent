"""对话接口的测试客户端，Java 和 Python 共用。"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

PREFIX = "/api/ragent"
Event = tuple[str, Any]


@dataclass
class Reply:
    status: int
    content_type: str
    events: list[Event] = field(default_factory=list)
    json: Any = None

    def first(self, name: str) -> Any:
        return next((data for event, data in self.events if event == name), None)


class AgentClient:
    def __init__(self, base_url: str, token: str | None):
        headers = {"Authorization": token} if token else {}
        self.http = httpx.AsyncClient(base_url=base_url + PREFIX, headers=headers, timeout=120)

    async def close(self) -> None:
        await self.http.aclose()

    async def call(self, method: str, path: str, **kwargs) -> Reply:
        response = await self.http.request(method, path, **kwargs)
        return Reply(response.status_code, response.headers.get("content-type", ""), json=response.json())

    async def stream(
        self, method: str, path: str, on_event: Callable[[Event], Awaitable[bool | None]] | None = None, **kwargs
    ) -> Reply:
        """on_event 返回 True 时立刻断开连接，模拟用户关页面。"""
        headers = {"Accept": "text/event-stream"}
        async with self.http.stream(method, path, headers=headers, **kwargs) as response:
            reply = Reply(response.status_code, response.headers.get("content-type", ""))
            if "text/event-stream" not in reply.content_type:
                await response.aread()
                reply.json = response.json() if response.content else None
                return reply
            name, data = "message", []
            async for line in response.aiter_lines():
                if line.startswith("event:"):
                    name = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif not line and data:
                    text = "\n".join(data)
                    event = (name, text if text == "[DONE]" else json.loads(text))
                    reply.events.append(event)
                    name, data = "message", []
                    if on_event and await on_event(event):
                        break
            return reply

    async def chat(self, question: str, conversation_id: str | None = None, on_event=None) -> Reply:
        params = {"question": question} | ({"conversationId": conversation_id} if conversation_id else {})
        return await self.stream("GET", "/agent/v1/chat", on_event, params=params)

    async def confirm(self, conversation_id: str | None, message_id: str | None, approved: bool) -> Reply:
        body = {"conversationId": conversation_id, "messageId": message_id, "approved": approved}
        return await self.stream("POST", "/agent/v1/chat/confirm", json=body)

    async def stop(self, task_id: str) -> Reply:
        return await self.call("POST", "/agent/v1/stop", params={"taskId": task_id})

    async def messages(self, conversation_id: str) -> list[dict]:
        return (await self.call("GET", f"/agent/v1/conversations/{conversation_id}/messages")).json["data"]


async def settled_messages(client: AgentClient, conversation_id: str, count: int, limit: float = 10) -> list[dict]:
    """断开连接后服务端异步收尾，等到消息条数够了再返回。"""
    for _ in range(int(limit / 0.2)):
        messages = await client.messages(conversation_id)
        if len(messages) >= count:
            return messages
        await asyncio.sleep(0.2)
    return await client.messages(conversation_id)
