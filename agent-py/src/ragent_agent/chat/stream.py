"""一次运行到浏览器的事件通道。"""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

from starlette.responses import StreamingResponse

DONE = "[DONE]"


class EventStream:
    def __init__(self, timeout_seconds: float):
        self._timeout = timeout_seconds
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._closed = False
        self._on_abandon: Callable[[], None] | None = None

    def on_abandon(self, callback: Callable[[], None]) -> None:
        """对端断开或超时、而运行还没结束时调用。"""
        self._on_abandon = callback

    def send(self, event: str, data: Any) -> None:
        if self._closed:
            return
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        self._queue.put_nowait(f"event:{event}\ndata:{text}\n\n")

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._queue.put_nowait(None)

    def abandon(self) -> None:
        if not self._closed:
            self._closed = True
            if self._on_abandon:
                self._on_abandon()

    async def frames(self) -> AsyncIterator[str]:
        try:
            async with asyncio.timeout(self._timeout):
                while (frame := await self._queue.get()) is not None:
                    yield frame
        except TimeoutError:
            self.abandon()


class EventStreamResponse(StreamingResponse):
    def __init__(self, stream: EventStream):
        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        super().__init__(stream.frames(), media_type="text/event-stream", headers=headers)
        self._stream = stream

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # 断开时响应任务会被取消，可能停在发送上，生成器自己不一定能及时收到
            self._stream.abandon()
