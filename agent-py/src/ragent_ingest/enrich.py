"""数据通道里用模型加工的两步：全文加工（分块之前）和分块加工（向量化之前）。

结果只影响怎么被检索到：关键词、摘要、问题加进用来算向量的文本，元数据存进向量表，正文不变。
唯一的例外是“整理全文”，它会替换正文。
"""

import asyncio
import json
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from ragent_agent.errors import ServiceError
from ragent_agent.llm.router import ModelCallError, ModelRouter
from ragent_agent.llm.text import strip_code_fence
from ragent_ingest import prompts
from ragent_ingest.chunking import Chunk
from ragent_ingest.parsers.blocks import Block, Heading, ListBlock, Paragraph, render
from ragent_ingest.parsers.markdown import parse_markdown
from ragent_ingest.spec import Enhancer, Enricher, Task

log = logging.getLogger(__name__)

# 每份文档同时发几个模型请求
_CONCURRENCY = 4
# 整理全文时每次交给模型多少字，太长模型写不完
_SEGMENT_CHARS = 4000
# 全文超过这么多字就不整理了，又慢又贵
MAX_REWRITE_CHARS = 200_000
# 整理后变短这么多，多半是模型自作主张概括了
_MIN_KEPT = 0.6
# 提关键词、元数据时最多看多少字
_INPUT_CHARS = 60_000
_MAX_ITEMS = 20
_LABELS = {"keywords": "关键词", "summary": "摘要", "questions": "问题", "metadata": "元数据"}


class _BadAnswer(Exception):
    """模型返回了东西，但不是要的格式。"""


@dataclass
class Tally:
    """数一数成功和失败。有成功的就继续往下走，全部失败才算这一步失败。"""

    done: int = 0
    errors: Counter[str] = field(default_factory=Counter)

    @property
    def failed(self) -> int:
        return self.errors.total()

    def check(self) -> None:
        if self.failed and not self.done:
            raise ServiceError(f"模型加工全部失败：{self.errors.most_common(1)[0][0]}")

    def note(self) -> str:
        return f"{self.failed} 次加工失败已跳过，例如：{self.errors.most_common(1)[0][0]}" if self.failed else ""


@dataclass
class DocumentNotes:
    """全文加工的结果，每个分块都会带上。"""

    keywords: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class Processor:
    def __init__(self, router: ModelRouter):
        self._router = router

    # ---------------------------------------------------------------- 全文
    async def enhance(self, blocks: list[Block], enhancer: Enhancer, variables: dict[str, str]) -> tuple[list[Block], DocumentNotes, str]:
        """返回新的内容块、全文的关键词和元数据、说明。"""
        ask, tally, messages = self._asker(enhancer.model_id), Tally(), []
        notes = DocumentNotes()
        tasks = {task.type: task for task in enhancer.tasks}
        # 先整理，后面的关键词和元数据看的是整理后的内容
        if task := tasks.pop("context_enhance", None):
            blocks, message = await self._rewrite(blocks, task, variables, ask, tally)
            messages.append(message)
        text = render(blocks)
        if tasks and len(text) > _INPUT_CHARS:
            messages.append(f"文档较长，关键词和元数据只看了前 {_INPUT_CHARS // 10000} 万字")
        variables = variables | {"text": text[:_INPUT_CHARS], "content": text[:_INPUT_CHARS]}

        async def run(kind: str, task: Task) -> None:
            if (value := await _attempt(ask, task, prompts.ENHANCE[kind], variables, tally)) is not None:
                setattr(notes, kind, value)

        await asyncio.gather(*(run(kind, task) for kind, task in tasks.items()))
        tally.check()
        if notes.keywords:
            messages.append(f"关键词：{'、'.join(notes.keywords)}")
        if notes.metadata:
            messages.append(f"元数据：{json.dumps(notes.metadata, ensure_ascii=False)[:500]}")
        return blocks, notes, "；".join(filter(None, [*messages, tally.note()]))

    async def _rewrite(self, blocks: list[Block], task: Task, variables: dict[str, str], ask, tally: Tally) -> tuple[list[Block], str]:
        """按段交给模型。表格、图片、代码不给模型，原样保留。"""
        segments = _segments(blocks)
        size = sum(len(render(segment)) for segment, loose in segments if loose)
        if size > MAX_REWRITE_CHARS:
            return blocks, f"全文超过 {MAX_REWRITE_CHARS // 10000} 万字，没有整理"
        kept = 0

        async def rewrite(segment: list[Block]) -> list[Block]:
            nonlocal kept
            text = render(segment).strip()
            if len(text) <= 2 * _SEGMENT_CHARS:
                filled = variables | {"text": text, "content": text}
                answer = await _attempt(ask, task, prompts.ENHANCE["context_enhance"], filled, tally)
                if answer and len(answer) >= len(text) * _MIN_KEPT:
                    return parse_markdown(answer)
            kept += 1
            return segment

        async def same(segment: list[Block]) -> list[Block]:
            return segment

        parts = await asyncio.gather(*(rewrite(segment) if loose else same(segment) for segment, loose in segments))
        total = sum(loose for _, loose in segments)
        message = f"整理了 {total - kept} 段" + (f"，{kept} 段保留原文（出错、被截断或明显变短）" if kept else "")
        return [block for part in parts for block in part], message

    # ---------------------------------------------------------------- 分块
    async def enrich(self, chunks: list[Chunk], enricher: Enricher, variables: dict[str, str]) -> tuple[list[Chunk], str, dict[str, Any]]:
        """返回新的分块、说明、第一块的结果（给用户看效果）。"""
        ask, tally = self._asker(enricher.model_id), Tally()
        results: list[dict[str, Any]] = [{} for _ in chunks]

        async def run(index: int, task: Task) -> None:
            text = chunks[index].content[:_INPUT_CHARS]
            filled = variables | {"text": text, "content": text, "chunkIndex": str(index)}
            if (value := await _attempt(ask, task, prompts.ENRICH[task.type], filled, tally)) is not None:
                results[index][task.type] = value

        await asyncio.gather(*(run(index, task) for index in range(len(chunks)) for task in enricher.tasks))
        tally.check()
        kinds = "、".join(_LABELS[task.type] for task in enricher.tasks)
        message = "；".join(filter(None, [f"给 {len(chunks)} 块加了{kinds}", tally.note()]))
        return [_apply(chunk, result) for chunk, result in zip(chunks, results, strict=True)], message, results[0]

    def _asker(self, model_id: str | None) -> Callable[[str, str, str], Awaitable[str]]:
        slots = asyncio.Semaphore(_CONCURRENCY)

        async def ask(purpose: str, system: str, user: str) -> str:
            async with slots:
                answer = await self._router.complete(
                    [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    purpose=f"ingest_{purpose}", model_id=model_id,
                )
            if answer.truncated:
                raise _BadAnswer("内容太长，模型没写完")
            return answer.text

        return ask


def attach(chunks: list[Chunk], notes: DocumentNotes) -> list[Chunk]:
    """每个分块带上全文的关键词和元数据。"""
    extra = f"\n文档关键词：{'、'.join(notes.keywords)}" if notes.keywords else ""
    return [
        replace(chunk, embedding_text=chunk.embedding_text + extra, metadata=notes.metadata | chunk.metadata) for chunk in chunks
    ]


def _apply(chunk: Chunk, result: dict[str, Any]) -> Chunk:
    lines = [chunk.embedding_text]
    for kind in ("keywords", "summary", "questions"):
        if value := result.get(kind):
            lines.append(f"{_LABELS[kind]}：{value if isinstance(value, str) else ('、' if kind == 'keywords' else ' ').join(value)}")
    named = {kind: value for kind, value in result.items() if kind != "metadata"}
    # 来源、图片这些字段程序要用，不能被模型写的盖掉
    return replace(chunk, embedding_text="\n".join(lines), metadata=result.get("metadata", {}) | named | chunk.metadata)


def _segments(blocks: Sequence[Block]) -> list[tuple[list[Block], bool]]:
    """切成一段一段，布尔值表示要不要交给模型。尽量在标题前面断开。"""
    segments: list[tuple[list[Block], bool]] = []
    size = 0
    for block in blocks:
        loose = isinstance(block, Heading | Paragraph | ListBlock)
        length = len(render([block]))
        same_kind = segments and segments[-1][1] == loose
        full = size + length > _SEGMENT_CHARS or (isinstance(block, Heading) and size > _SEGMENT_CHARS // 2)
        if not same_kind or (loose and full):
            segments.append(([], loose))
            size = 0
        segments[-1][0].append(block)
        size += length
    # 只有标题的段没什么可整理的
    return [(segment, loose and any(isinstance(block, Paragraph | ListBlock) for block in segment)) for segment, loose in segments]


async def _attempt(ask, task: Task, default_prompt: str, variables: dict[str, str], tally: Tally) -> Any | None:
    """做一项加工，失败了记一笔，返回 None。"""
    user = variables["text"]
    if task.user_prompt_template and task.user_prompt_template.strip():
        user = task.user_prompt_template
        # 正文最后填，免得正文里恰好有 {{fileName}} 也被换掉
        for name in ("fileName", "mimeType", "chunkIndex", "content", "text"):
            user = user.replace("{{" + name + "}}", variables.get(name, ""))
    system = task.system_prompt if task.system_prompt and task.system_prompt.strip() else default_prompt
    try:
        value = _READERS[task.type](await ask(task.type, system, user))
    except (ModelCallError, _BadAnswer) as e:
        tally.errors[str(e)] += 1
        log.warning("加工失败, 已跳过, 类型: %s, 原因: %s", task.type, e)
        return None
    tally.done += 1
    return value


# ------------------------------------------------------------------ 读模型的回答
def _read_text(answer: str) -> str:
    if text := strip_code_fence(answer):
        return text
    raise _BadAnswer("模型没有返回内容")


def _read_list(answer: str) -> list[str]:
    value = _read_json(answer, "[", "]")
    items = [str(item).strip() for item in value if isinstance(item, str | int | float) and str(item).strip()]
    return list(dict.fromkeys(items))[:_MAX_ITEMS]


def _read_object(answer: str) -> dict[str, Any]:
    return _read_json(answer, "{", "}")


def _read_json(answer: str, opening: str, closing: str) -> Any:
    """模型常在 JSON 前后加话，只取括号里的部分。"""
    text = strip_code_fence(answer)
    start, end = text.find(opening), text.rfind(closing)
    try:
        return json.loads(text[start:end + 1])
    except ValueError:
        raise _BadAnswer("模型返回的不是要求的 JSON") from None


_READERS: dict[str, Callable[[str], Any]] = {
    "context_enhance": _read_text, "summary": _read_text, "keywords": _read_list, "questions": _read_list, "metadata": _read_object,
}
