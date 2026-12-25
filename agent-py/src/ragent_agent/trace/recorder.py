"""把一次运行的 span 收成一份链路。"""

import json
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor
from opentelemetry.trace import Span, StatusCode

_TEXT_MAX = 4000
# 根节点一直没结束的运行最多留几份，防止泄漏
_OPEN_MAX = 200

# 各处的属性名统一成几个好认的。前面的优先
_FIELDS = {
    "tool": ("gen_ai.tool.name",),
    "input": ("gen_ai.tool.call.arguments", "tool_arguments", "langfuse.observation.input"),
    "output": ("gen_ai.tool.call.result", "tool_response", "gen_ai.output.messages", "langfuse.observation.output"),
    "purpose": ("ragent.generation.purpose",),
    "model": ("gen_ai.request.model",),
    "finish": ("gen_ai.response.finish_reasons",),
    "inputTokens": ("gen_ai.usage.input_tokens",),
    "outputTokens": ("gen_ai.usage.output_tokens",),
    "warning": ("langfuse.observation.status_message",),
}
_PROMPT = "gen_ai.input.messages"


@dataclass
class RunTrace:
    trace_id: str
    # 按开始时间排，第一个是根节点
    spans: list[dict[str, Any]] = field(default_factory=list)

    @property
    def root(self) -> dict[str, Any]:
        return self.spans[0]


class Recorder(SpanProcessor):
    """只收 watch 过的运行。Langfuse 开着时别的运行也会产生 span，不归这里管。"""

    def __init__(self) -> None:
        self._open: OrderedDict[int, list[ReadableSpan]] = OrderedDict()

    def watch(self, trace_id: int) -> None:
        self._open[trace_id] = []
        while len(self._open) > _OPEN_MAX:
            self._open.popitem(last=False)

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        pass

    def on_end(self, span: ReadableSpan) -> None:
        if span.context and (spans := self._open.get(span.context.trace_id)) is not None:
            spans.append(span)

    def take(self, trace_id: int) -> RunTrace | None:
        spans = self._open.pop(trace_id, None)
        if not spans:
            return None
        # 收到的次序就是结束的次序。很多环节不到一毫秒，靠时间分不出先后
        ended = {id(span): n for n, span in enumerate(spans)}
        spans.sort(key=lambda span: (span.parent is not None, span.start_time or 0))
        begin = spans[0].start_time or 0
        return RunTrace(f"{trace_id:032x}", [_slim(span, begin, ended[id(span)]) for span in spans])


def _slim(span: ReadableSpan, begin: int, ended: int) -> dict[str, Any]:
    """只留排查用得上的，长文本截断。"""
    attributes: Mapping[str, Any] = span.attributes or {}
    start, end = span.start_time or begin, span.end_time or span.start_time or begin
    data: dict[str, Any] = {
        "id": f"{span.context.span_id:016x}" if span.context else "",
        "parent": f"{span.parent.span_id:016x}" if span.parent else None,
        "name": span.name,
        "at": (start - begin) // 1_000_000,
        "ms": (end - start) // 1_000_000,
        "ended": ended,
        "error": _error(span),
    }
    for key, names in _FIELDS.items():
        value = next((attributes[name] for name in names if attributes.get(name) not in (None, "")), None)
        data[key] = _clip(list(value) if isinstance(value, tuple) else value)
    # 发给模型的内容越靠后越重要：最新的工具结果和任务进展都在末尾
    if data["input"] is None and (prompt := attributes.get(_PROMPT)):
        data["input"] = "…" + str(prompt)[-_TEXT_MAX:]
    if usage := attributes.get("langfuse.observation.usage_details"):
        counts = json.loads(str(usage))
        data["inputTokens"] = counts.get("input", 0) + counts.get("input_cached_tokens", 0)
        data["outputTokens"] = counts.get("output")
    for side in ("in", "out"):
        if (items := attributes.get(f"ragent.items.{side}")) is not None:
            data[side] = json.loads(str(items))
    known = {name for names in _FIELDS.values() for name in names}
    extra = {
        key.removeprefix("ragent."): _clip(list(value) if isinstance(value, tuple) else value)
        for key, value in attributes.items()
        if key.startswith("ragent.") and not key.startswith("ragent.items.") and key not in known
    }
    return {key: value for key, value in (data | {"extra": extra or None}).items() if value is not None}


def _error(span: ReadableSpan) -> str | None:
    if span.status.status_code is not StatusCode.ERROR:
        return None
    for event in span.events:
        if event.name == "exception" and event.attributes:
            return _clip(f"{event.attributes.get('exception.type')}: {event.attributes.get('exception.message')}")
    return span.status.description or "出错"


def _clip(value: Any) -> Any:
    if isinstance(value, str) and len(value) > _TEXT_MAX:
        return f"{value[:_TEXT_MAX]}…（共 {len(value)} 字）"
    return value
