"""逐行返回 JSON。没有结果可发时每 15 秒发一个 ping，Java 靠它分清“还在处理”和“已经挂了”。"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from starlette.responses import StreamingResponse

from ragent_agent.errors import SERVICE_ERROR, SERVICE_ERROR_MESSAGE, AppError

log = logging.getLogger(__name__)

PING_SECONDS = 15
# 对端收得慢时先停下来，不在内存里堆
_BUFFER = 16

Line = dict[str, Any]
Work = Callable[[Callable[[Line], Awaitable[None]]], Awaitable[None]]


class LineResponse(StreamingResponse):
    def __init__(self, work: Work):
        super().__init__(self._lines(), media_type="application/x-ndjson")
        self._work = work
        self._queue: asyncio.Queue[Line | None] = asyncio.Queue(_BUFFER)

    async def __call__(self, scope, receive, send) -> None:
        """对端断开就立刻取消手上的活，不等到下一次发送才发现。"""
        tasks = [
            asyncio.create_task(self._run()),
            asyncio.create_task(super().__call__(scope, receive, send)),
            asyncio.create_task(self.listen_for_disconnect(receive)),
        ]
        try:
            await asyncio.wait(tasks[1:], return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self) -> None:
        try:
            await self._work(self._queue.put)
        except AppError as e:
            log.warning("处理失败, code=%s %s", e.code, e.message)
            await self._queue.put({"type": "error", "code": e.code, "message": e.message})
        except Exception:
            log.exception("处理失败")
            await self._queue.put({"type": "error", "code": SERVICE_ERROR, "message": SERVICE_ERROR_MESSAGE})
        await self._queue.put(None)

    async def _lines(self) -> AsyncIterator[bytes]:
        while True:
            try:
                async with asyncio.timeout(PING_SECONDS):
                    line = await self._queue.get()
            except TimeoutError:
                line = {"type": "ping"}
            if line is None:
                return
            yield json.dumps(line, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
