"""一份文档的处理过程：解析 → [全文加工] → 分块 → [分块加工] → 向量化。

中括号里的两步只有数据通道才有，可以带执行条件。每做完一步就报告一次。
"""

import asyncio
import base64
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

from ragent_agent.errors import SERVICE_ERROR_MESSAGE, AppError, ClientError
from ragent_agent.llm.router import ModelRouter
from ragent_ingest.chunking import Chunk, chunk
from ragent_ingest.conditions import Condition, Facts
from ragent_ingest.embedding import embed
from ragent_ingest.enrich import DocumentNotes, Processor, attach
from ragent_ingest.parsers.blocks import Parsed, render
from ragent_ingest.parsers.registry import Parsers, Source, file_type
from ragent_ingest.spec import DocumentRequest, Processing

log = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], Awaitable[None]]


class Pipeline:
    def __init__(self, parsers: Parsers, router: ModelRouter):
        self._parsers = parsers
        self._router = router
        self._processor = Processor(router)

    def check(self, processing: Processing) -> None:
        """选的模型要能用，不然每份文档都会失败。"""
        for model_id in processing.model_ids:
            if not self._router.has_chat_model(model_id):
                raise ClientError(f"数据通道里选的模型没有配置或已停用：{model_id}")

    async def run(self, request: DocumentRequest, data: bytes, emit: Emit) -> None:
        if not data:
            raise ClientError("文件内容为空")
        steps = _Steps(emit)
        source = Source(request.file_name, request.mime_type, data, request.document_id, request.asset_base_url)
        kind, processing = file_type(source.mime), request.processing

        async with steps.step("parse") as step:
            if processing and processing.allowed_types and kind not in processing.allowed_types:
                raise ClientError(f"数据通道只接受 {'、'.join(processing.allowed_types)}，这份文件是 {kind}")
            parsed = await self._parsers.parse(source, request.parse_profile)
            step.note(f"{parsed.parser} 解析出 {len(parsed.blocks)} 个段落、表格等内容块", parsed.note)
        if processing:
            self.check(processing)
            chunks = await self._process(request, processing, source, kind, parsed, steps)
        else:
            chunks = await self._chunk(parsed.blocks, request, steps)
        origin = {"source_file": source.name} if source.name.strip() else {}
        async with steps.step("embed"):
            # 边算边发，不攒着
            items = iter(chunks)
            async for vector in embed(self._router, [item.embedding_text for item in chunks], request.vector):
                item = next(items)
                await emit({"type": "chunk", "index": item.index, "content": item.content, "embeddingText": item.embedding_text,
                            "metadata": item.metadata | origin, "vector": vector})
        for asset in parsed.assets:
            await emit({"type": "asset", "key": asset.key, "mime": asset.mime, "data": base64.b64encode(asset.data).decode()})
        await emit({"type": "done", "parser": parsed.parser, "chunkCount": len(chunks)})
        log.info("文档处理完成, 文档: %s, 类型: %s, 解析器: %s, 分块: %s, 图片: %s, 耗时: %s", request.document_id,
                 request.mime_type, parsed.parser, len(chunks), len(parsed.assets), steps.summary())

    async def _process(self, request: DocumentRequest, processing: Processing, source: Source, kind: str, parsed: Parsed,
                       steps: "_Steps") -> list[Chunk]:
        """数据通道：分块前后各加一步模型加工。"""
        blocks, notes = parsed.blocks, DocumentNotes()
        facts = Facts(kind, source.name, len(source.data), len(render(blocks)))
        variables = {"fileName": source.name, "mimeType": source.mime}
        if enhancer := processing.enhancer:
            async with steps.step("enhance") as step:
                if step.meets(enhancer.condition, facts):
                    blocks, notes, message = await self._processor.enhance(blocks, enhancer, variables)
                    step.note(message)
        chunks = await self._chunk(blocks, request, steps)
        if enricher := processing.enricher:
            async with steps.step("enrich") as step:
                if step.meets(enricher.condition, replace(facts, chunkCount=len(chunks))):
                    chunks, message, step.sample = await self._processor.enrich(chunks, enricher, variables)
                    step.note(message)
        return attach(chunks, notes)

    @staticmethod
    async def _chunk(blocks, request: DocumentRequest, steps: "_Steps") -> list[Chunk]:
        async with steps.step("chunk") as step:
            chunks = await asyncio.to_thread(chunk, blocks, request.budget)
            if not chunks:
                raise ClientError("文件里没有可以入库的文字")
            step.note(f"分成 {len(chunks)} 块")
        return chunks


class _Step:
    message = ""
    status = "success"
    # 给用户看效果的样例，目前只有分块加工的第一块
    sample: dict[str, Any] | None = None

    def note(self, *messages: str) -> None:
        self.message = "；".join(filter(None, messages))

    def meets(self, condition: Condition | None, facts: Facts) -> bool:
        rule = condition.unmet(facts) if condition else None
        if rule:
            self.status, self.message = "skipped", f"不满足条件：{rule}"
        return rule is None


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
            step.status, step.message = "failed", e.message if isinstance(e, AppError) else SERVICE_ERROR_MESSAGE
            await self._report(name, started, step)
            raise
        await self._report(name, started, step)

    async def _report(self, name: str, started: float, step: _Step) -> None:
        self._durations[name] = duration = round((time.monotonic() - started) * 1000)
        line = {"type": "step", "name": name, "status": step.status, "durationMs": duration, "message": step.message}
        await self._emit(line | ({"sample": step.sample} if step.sample else {}))

    def summary(self) -> str:
        return ", ".join(f"{name} {duration}ms" for name, duration in self._durations.items())
