"""链路追踪，用 OpenTelemetry 发到 Langfuse。

主模型和工具的 span 由 Pydantic AI 自带的埋点产生，这里补上运行根节点、检索各阶段和辅助模型调用。
关闭时用的是 OpenTelemetry 的空实现，调用方不用判断开关。
"""

import base64
import json
import logging
import os
import socket
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanLimits, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import Span
from pydantic_ai.models.instrumented import InstrumentationSettings

from ragent_agent.config import Trace

log = logging.getLogger(__name__)

CONTRACT_VERSION = "3"
# generation 的用途，下游按它归类成本
MAIN = "main"
FINAL_ANSWER = "final_answer"

_identity: ContextVar[Mapping[str, str] | None] = ContextVar("trace_identity", default=None)
_purpose: ContextVar[str] = ContextVar("trace_purpose", default=MAIN)


class _IdentityProcessor(SpanProcessor):
    """每个 span 都带上用户、会话和任务。Langfuse 不会回填父节点的，缺了就按用户过滤不到。"""

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        for key, value in (_identity.get() or {}).items():
            span.set_attribute(key, value)
        # 框架给每次模型请求建的 span 名字是 chat 加模型名
        if getattr(span, "name", "").startswith("chat "):
            span.set_attribute("langfuse.observation.type", "generation")
            span.set_attribute("ragent.generation.purpose", _purpose.get())


class Tracing:
    """进程内一份。enabled 为假时 tracer 是空实现，instrumentation 为 None。"""

    def __init__(self, settings: Trace, service_name: str, exporter: SpanExporter | None = None):
        self._capture = settings.capture_content
        self._max_field = settings.max_field_chars
        self._provider: TracerProvider | None = None
        self.instrumentation: InstrumentationSettings | None = None
        if settings.enabled:
            self._provider = _build_provider(settings, service_name, exporter or _langfuse(settings))
            self.instrumentation = InstrumentationSettings(
                tracer_provider=self._provider, include_content=settings.capture_content
            )
            log.info("链路追踪已启用, 上报至 %s", settings.endpoint)
        self._tracer = trace.get_tracer("ragent-agent", tracer_provider=self._provider or trace.NoOpTracerProvider())

    def shutdown(self) -> None:
        """把还没发出去的发完。"""
        if self._provider:
            self._provider.shutdown()

    # ---------------------------------------------------------------- 建 span
    @contextmanager
    def run(self, kind: str, *, user_id: str, conversation_id: str, task_id: str, reply_to: str) -> Iterator[Span]:
        """一次运行的根节点。kind：ask 提问，confirm_resume 确认后续跑，learn 后台学习。"""
        identity = {
            "langfuse.user.id": user_id,
            "langfuse.session.id": conversation_id,
            "ragent.task.id": task_id,
            "ragent.reply_to.message_id": reply_to,
        }
        token = _identity.set({key: value for key, value in identity.items() if value})
        name = f"ragent.run.{kind}"
        attributes = {
            "langfuse.trace.name": name,
            "langfuse.observation.type": "agent",
            "ragent.run.kind": kind,
            "ragent.contract.version": CONTRACT_VERSION,
        }
        try:
            # 后台学习在运行结束后才开始，不能挂到别的节点下面
            with self._tracer.start_as_current_span(name, context=Context(), attributes=attributes) as span:
                yield span
        finally:
            _identity.reset(token)

    @contextmanager
    def span(self, name: str, kind: str = "span", **attributes: Any) -> Iterator[Span]:
        """不在一次运行里（比如入口审核）就不记，免得多出孤立的链路。"""
        if not trace.get_current_span().get_span_context().is_valid:
            yield trace.INVALID_SPAN
            return
        with self._tracer.start_as_current_span(name) as span:
            span.set_attribute("langfuse.observation.type", kind)
            for key, value in attributes.items():
                span.set_attribute(f"ragent.{key}", value)
            yield span

    @contextmanager
    def generation(self, purpose: str, provider: str, model: str) -> Iterator[Span]:
        """辅助模型的一次真实请求。降级时每个候选各一条。只记模型和用量，不记正文。"""
        with self.span(f"{purpose} {model}", "generation") as span:
            span.set_attribute("ragent.generation.purpose", purpose)
            span.set_attribute("gen_ai.provider.name", provider)
            span.set_attribute("gen_ai.request.model", model)
            yield span

    @contextmanager
    def purpose(self, purpose: str) -> Iterator[None]:
        """标明接下来由框架发起的模型请求是干什么用的。"""
        token = _purpose.set(purpose)
        try:
            yield
        finally:
            _purpose.reset(token)

    # ---------------------------------------------------------------- 内容
    def content(self, span: Span, *, input: Any = None, output: Any = None) -> None:
        """记录正文，关闭内容采集时什么都不写。"""
        if not self._capture or not span.is_recording():
            return
        for key, value in (("input", input), ("output", output)):
            if value is not None:
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
                if len(text) > self._max_field:
                    text = f"{text[: self._max_field]}…（共 {len(text)} 字）"
                span.set_attribute(f"langfuse.observation.{key}", text)


def mark_purpose(purpose: str) -> None:
    """改当前这次模型请求的用途。钩子执行时它的 span 已经建好了。"""
    trace.get_current_span().set_attribute("ragent.generation.purpose", purpose)


def record_usage(span: Span, usage: Mapping[str, Any] | None) -> None:
    """各家的用量字段归成一种。四项互不重叠，total 照抄上游。"""
    if not usage or not span.is_recording():
        return
    details = usage.get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens")
    prompt = usage.get("prompt_tokens", usage.get("total_tokens"))
    counts = {
        "input": prompt - (cached or 0) if prompt is not None else None,
        "input_cached_tokens": cached,
        "output": usage.get("completion_tokens"),
        "total": usage.get("total_tokens"),
    }
    known = {key: value for key, value in counts.items() if value is not None}
    span.set_attribute("langfuse.observation.usage_details", json.dumps(known))


def warn(span: Span, message: str) -> None:
    """降级了但流程还在继续。"""
    span.set_attribute("langfuse.observation.level", "WARNING")
    span.set_attribute("langfuse.observation.status_message", message)


def _langfuse(settings: Trace) -> SpanExporter:
    if not (settings.endpoint and settings.public_key and settings.secret_key):
        raise ValueError("agent.trace 已开启，但 endpoint / public-key / secret-key 没有配置齐全")
    credential = base64.b64encode(f"{settings.public_key}:{settings.secret_key}".encode()).decode()
    return OTLPSpanExporter(
        endpoint=settings.endpoint,
        headers={"Authorization": f"Basic {credential}", "x-langfuse-ingestion-version": "4"},
    )


def _build_provider(settings: Trace, service_name: str, exporter: SpanExporter) -> TracerProvider:
    resource = {
        "service.name": service_name,
        "service.instance.id": os.environ.get("HOSTNAME") or socket.gethostname(),
        "service.version": settings.service_version,
        "deployment.environment.name": settings.environment,
    }
    provider = TracerProvider(
        resource=Resource.create({key: value for key, value in resource.items() if value}),
        span_limits=SpanLimits(max_attribute_length=settings.max_attribute_chars),
        shutdown_on_exit=False,
    )
    provider.add_span_processor(_IdentityProcessor())
    provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider


# 没有传入追踪时的默认值，测试和脚本用
DISABLED = Tracing(Trace(enabled=False), "")
