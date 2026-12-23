"""一份文档的处理过程：解析 → 分块 → 向量化。每做完一步就报告一次，结果边出边发。"""

import asyncio
import base64
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from ragent_agent.errors import SERVICE_ERROR_MESSAGE, AppError, ClientError
from ragent_agent.llm.router import ModelRouter
from ragent_ingest.chunking import chunk
from ragent_ingest.embedding import embed
from ragent_ingest.parsers.registry import Parsers, Source
from ragent_ingest.spec import DocumentRequest

log = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], Awaitable[None]]


class Pipeline:
    def __init__(self, parsers: Parsers, router: ModelRouter):
        self._parsers = parsers
        self._router = router

    async def run(self, request: DocumentRequest, data: bytes, emit: Emit) -> None:
        if not data:
            raise ClientError("文件内容为空")
        steps = _Steps(emit)
        source = Source(request.file_name, request.mime_type, data, request.document_id, request.asset_base_url)

        async with steps.step("parse") as step:
            parsed = await self._parsers.parse(source, request.parse_profile)
            step.note(f"{parsed.parser} 解析出 {len(parsed.blocks)} 个段落、表格等内容块", parsed.note)
        async with steps.step("chunk") as step:
            chunks = await asyncio.to_thread(chunk, parsed.blocks, request.budget)
            if not chunks:
                raise ClientError("文件里没有可以入库的文字")
            step.note(f"分成 {len(chunks)} 块")
        async with steps.step("embed"):
            vectors = await embed(self._router, [item.embedding_text for item in chunks], request.vector)

        for asset in parsed.assets:
            data = base64.b64encode(asset.data).decode()
            await emit({"type": "asset", "key": asset.key, "mime": asset.mime, "data": data})
        origin = {"source_file": source.name} if source.name.strip() else {}
        for item, vector in zip(chunks, vectors, strict=True):
            await emit({"type": "chunk", "index": item.index, "content": item.content, "embeddingText": item.embedding_text,
                        "metadata": item.metadata | origin, "vector": vector})
        await emit({"type": "done", "parser": parsed.parser, "chunkCount": len(chunks)})
        log.info("文档处理完成, 文档: %s, 类型: %s, 解析器: %s, 分块: %s, 图片: %s, 耗时: %s", request.document_id,
                 request.mime_type, parsed.parser, len(chunks), len(parsed.assets), steps.summary())


class _Step:
    message = ""

    def note(self, *messages: str) -> None:
        self.message = "；".join(filter(None, messages))


class _Steps:
    def __init__(self, emit: Emit):
        self._emit = emit
        self._durations: dict[str, int] = {}

    @asynccontextmanager
    async def step(self, name: str) -> AsyncIterator[_Step]:
        step, started = _Step(), time.monotonic()
        try:
            yield step
        except Exception as e:
            await self._report(name, started, "failed", e.message if isinstance(e, AppError) else SERVICE_ERROR_MESSAGE)
            raise
        await self._report(name, started, "success", step.message)

    async def _report(self, name: str, started: float, status: str, message: str) -> None:
        self._durations[name] = duration = round((time.monotonic() - started) * 1000)
        await self._emit({"type": "step", "name": name, "status": status, "durationMs": duration, "message": message})

    def summary(self) -> str:
        return ", ".join(f"{name} {duration}ms" for name, duration in self._durations.items())
