"""链路追踪，基于 OpenTelemetry。同一套埋点有两个去处，可以都不开、只开一个或都开：

- Langfuse：配置 agent.trace.enabled，长期开着看整体情况
- trace 模式：排查问题时临时打开，把一次运行的完整链路存进数据库，用法见 trace/__init__.py

主模型和工具的 span 由 Pydantic AI 自带的埋点产生，这里补上运行根节点、中间环节和辅助模型调用。
新加的工具自动有记录；新加的中间环节用 stage 包一下就有。都没开时不采样，几乎没有开销，调用方不用判断。
"""

import base64
import json
import logging
import os
import socket
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Protocol

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanLimits, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import Decision, ParentBased, Sampler, SamplingResult
from opentelemetry.trace import Span
from pydantic_ai.models.instrumented import InstrumentationSettings

from ragent_agent.config import Trace
from ragent_agent.trace.recorder import Recorder, RunTrace

log = logging.getLogger(__name__)

# generation 的用途，下游按它归类成本
MAIN = "main"
FINAL_ANSWER = "final_answer"

_identity: ContextVar[Mapping[str, str] | None] = ContextVar("trace_identity", default=None)
_purpose: ContextVar[str] = ContextVar("trace_purpose", default=MAIN)
# 这次运行是不是 trace 模式
_recording: ContextVar[bool] = ContextVar("trace_recording", default=False)


class Traceable(Protocol):
    """能在链路里跟踪去向的东西，比如一段原文。"""

    @property
    def trace_item(self) -> tuple[str, float | None, str]:
        """(身份, 分数, 给人看的名字)。"""
        ...


class Stage:
    """一个环节：进来哪些、留下哪些。东西在哪一步不见的，靠比对相邻环节找出来。"""

    def __init__(self, span: Span):
        self.span = span

    def keep(self, items: Iterable[Traceable]) -> None:
        self._set("out", items)

    def _set(self, side: str, items: Iterable[Traceable]) -> None:
        if self.span.is_recording():
            self.span.set_attribute(f"ragent.items.{side}", json.dumps([i.trace_item for i in items], ensure_ascii=False))


class _WhenNeeded(Sampler):
    """配了 Langfuse 就全采，否则只采 trace 模式的运行。"""

    def __init__(self, always: bool):
        self._always = always

    def should_sample(self, *args: Any, **kwargs: Any) -> SamplingResult:
        wanted = self._always or _recording.get()
        return SamplingResult(Decision.RECORD_AND_SAMPLE if wanted else Decision.DROP)

    def get_description(self) -> str:
        return "WhenNeeded"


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
    """进程内一份。"""

    def __init__(self, settings: Trace, service_name: str, exporter: SpanExporter | None = None):
        self._capture = settings.capture_content
        self._max_field = settings.max_field_chars
        self._exporting = settings.enabled
        self._recorder = Recorder()
        exporter = exporter or (_langfuse(settings) if settings.enabled else None)
        self._provider = _build_provider(settings, service_name, exporter, self._recorder)
        self._instrumentation = InstrumentationSettings(
            tracer_provider=self._provider, include_content=settings.capture_content
        )
        if settings.enabled:
            log.info("链路追踪已启用, 上报至 %s", settings.endpoint)
        self._tracer = trace.get_tracer("ragent-agent", tracer_provider=self._provider)

    def instrument(self, recording: bool) -> InstrumentationSettings | None:
        """框架自带埋点的设置。两个去处都没开时为 None，框架不埋点。"""
        return self._instrumentation if self._exporting or recording else None

    @property
    def instrumentation(self) -> InstrumentationSettings | None:
        return self.instrument(_recording.get())

    def shutdown(self) -> None:
        """把还没发出去的发完。"""
        self._provider.shutdown()

    # ---------------------------------------------------------------- 建 span
    @contextmanager
    def run(self, kind: str, *, user_id: str, conversation_id: str, task_id: str, reply_to: str,
            recording: bool = False) -> Iterator[Span]:
        """一次运行的根节点。kind：ask 提问，confirm_resume 确认后续跑，learn 后台学习，explore 不带会话的提问。

        recording 表示 trace 模式，结束后用 take 取走链路。
        """
        identity = {
            "langfuse.user.id": user_id,
            "langfuse.session.id": conversation_id,
            "ragent.task.id": task_id,
            "ragent.reply_to.message_id": reply_to,
        }
        token = _identity.set({key: value for key, value in identity.items() if value})
        mode = _recording.set(recording)
        name = f"ragent.run.{kind}"
        attributes = {
            "langfuse.trace.name": name,
            "langfuse.observation.type": "agent",
            "ragent.run.kind": kind,
        }
        try:
            # 后台学习在运行结束后才开始，不能挂到别的节点下面
            with self._tracer.start_as_current_span(name, context=Context(), attributes=attributes) as span:
                if recording:
                    self._recorder.watch(span.get_span_context().trace_id)
                yield span
        finally:
            _recording.reset(mode)
            _identity.reset(token)

    def take(self, root: Span) -> RunTrace | None:
        """取走一次运行的完整链路。不是 trace 模式时没有。"""
        return self._recorder.take(root.get_span_context().trace_id)

    @contextmanager
    def stage(self, name: str, items: Iterable[Traceable] | None = None, **attributes: Any) -> Iterator[Stage]:
        """一个会产生或筛掉东西的环节。items 是进来的，不传表示这一步是源头；留下的用 keep 交代。"""
        with self.span(name, "chain", **attributes) as span:
            stage = Stage(span)
            if items is not None:
                stage._set("in", items)
            yield stage

    @contextmanager
    def span(self, name: str, kind: str = "span", **attributes: Any) -> Iterator[Span]:
        """不在一次运行里（比如入口审核）就不记，免得多出孤立的链路。属性名会加上 ragent. 前缀。"""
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


def _build_provider(
    settings: Trace, service_name: str, exporter: SpanExporter | None, recorder: SpanProcessor
) -> TracerProvider:
    resource = {
        "service.name": service_name,
        "service.instance.id": os.environ.get("HOSTNAME") or socket.gethostname(),
        "service.version": settings.service_version,
        "deployment.environment.name": settings.environment,
    }
    provider = TracerProvider(
        sampler=ParentBased(root=_WhenNeeded(settings.enabled)),
        resource=Resource.create({key: value for key, value in resource.items() if value}),
        span_limits=SpanLimits(max_attribute_length=settings.max_attribute_chars),
        shutdown_on_exit=False,
    )
    provider.add_span_processor(_IdentityProcessor())
    provider.add_span_processor(recorder)
    if exporter:
        provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider


# 没有传入追踪时的默认值，测试和脚本用
DISABLED = Tracing(Trace(enabled=False), "")
