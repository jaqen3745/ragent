"""对话的发起、确认和收尾。同一会话同时只会有一个运行，由调用方（Java）加锁保证。"""

import asyncio
import dataclasses
import logging
from dataclasses import dataclass, field
from typing import Any

from opentelemetry.trace import Span
from psycopg_pool import AsyncConnectionPool
from pydantic_ai import CancellationToken, capture_run_messages
from pydantic_ai.exceptions import (
    ModelConnectionError,
    ModelOverloadedError,
    ModelRateLimitError,
    ModelServerError,
    ModelTimeoutError,
    ModelUnavailableError,
    RunCancelled,
)
from pydantic_ai.messages import (
    SYNTHESIZED_TOOL_RETURN_METADATA_KEY,
    ModelMessage,
    ModelRequest,
    ModelRequestPart,
    ModelResponse,
    TextPart,
    ToolReturnPart,
    repair_messages,
)
from pydantic_ai.run import AgentRunResultEvent
from pydantic_ai.tools import DeferredToolRequests
from pydantic_ai.usage import UsageLimits

from ragent_agent.agent.approval import asks_user, pending_of, settle
from ragent_agent.agent.completeness import IncompleteReply
from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.factory import ActiveAgent, AgentFactory
from ragent_agent.agent.skills import locked_tools
from ragent_agent.chat.bridge import EventBridge, Transcript
from ragent_agent.chat.facts import RunFacts
from ragent_agent.chat.guard import InputGuard
from ragent_agent.chat.state import SessionState, load_state, save_state
from ragent_agent.chat.store import AWAITING_CONFIRM, INTERRUPTED, NORMAL, ConversationStore
from ragent_agent.chat.stream import DONE, EventStream
from ragent_agent.chat.tasks import TaskManager
from ragent_agent.errors import ClientError
from ragent_agent.ids import Snowflake
from ragent_agent.memory.service import MemoryService
from ragent_agent.task.citations import CitationFilter
from ragent_agent.task.run import TaskRun
from ragent_agent.task.state import Workspace
from ragent_agent.task.store import TaskStore, build_record
from ragent_agent.trace.store import TraceMode, TraceStore
from ragent_agent.tracing import DISABLED, Tracing

log = logging.getLogger(__name__)

_GRACEFUL_CANCEL_SECONDS = 2
_DRAIN_SECONDS = 25
# 模型出错后，隔几秒再试
_RETRY_SECONDS = (1, 3)
_TRANSIENT = (ModelConnectionError, ModelTimeoutError, ModelServerError, ModelOverloadedError, ModelRateLimitError,
              ModelUnavailableError, IncompleteReply)
_CONFIRM_LOST_HINT = "系统繁忙，这一步没有执行，请把要办的事再说一遍"
_UNKNOWN_RESULT = "没有拿到结果，中途中断了。提交、修改类的操作可能已经生效：先查询核对，不要直接重新发起。"
_CORRECTED = "\n\n（系统核对后附注，用户已经看到：上面的回答有说错的地方，以下面为准）\n"


@dataclass(eq=False)
class Run:
    user_id: str
    conversation_id: str
    task_id: str
    title: str
    reply_to: str
    active: ActiveAgent
    history: list[ModelMessage]
    workspace: Workspace
    # 传给 Agent 的输入：新提问，或确认结果
    inputs: dict[str, Any]
    stream: EventStream
    facts: RunFacts
    # trace 模式，存下完整链路
    traced: bool = False
    denied: frozenset[str] = frozenset()
    token: CancellationToken = field(default_factory=CancellationToken)
    task: asyncio.Task | None = None
    cancelled: bool = False
    settling: bool = False

    async def cancel(self) -> None:
        """先让框架自己停下来保住已有内容，等不到再强行打断。"""
        self.cancelled = True
        self.token.cancel()
        if self.task and not self.task.done():
            _, unfinished = await asyncio.wait({self.task}, timeout=_GRACEFUL_CANCEL_SECONDS)
            # 已经在收尾就让它做完，打断了会丢消息
            if unfinished and not self.settling:
                log.warning("等待运行响应停止超时，强行打断, taskId: %s", self.task_id)
                self.task.cancel()


@dataclass
class Outcome:
    messages: list[ModelMessage]
    requests: DeferredToolRequests | None = None
    broken: bool = False
    # 坏在模型那边，过一会儿可能就好了
    transient: bool = False
    tokens: int = 0


def closed_off(messages: list[ModelMessage]) -> list[ModelMessage]:
    """给没有结果的工具调用补上结果。

    确认后进程没了、确认卡片没存下时，历史里会留下这种调用，框架不肯在它后面接新提问，
    不补的话这个会话再也用不了。只在没有待确认的卡片时用。
    """
    return [
        dataclasses.replace(message, parts=[
            dataclasses.replace(part, content=_UNKNOWN_RESULT) if _made_up(part) else part for part in message.parts
        ]) if isinstance(message, ModelRequest) and any(map(_made_up, message.parts)) else message
        for message in repair_messages(messages)
    ]


def _made_up(part: ModelRequestPart) -> bool:
    """框架补的结果，不是工具真的返回的。"""
    return (isinstance(part, ToolReturnPart) and isinstance(part.metadata, dict)
            and bool(part.metadata.get(SYNTHESIZED_TOOL_RETURN_METADATA_KEY)))


def with_corrections(messages: list[ModelMessage], errors: list[str]) -> list[ModelMessage]:
    """把更正接在历史里最后那段回答后面。"""
    note = _CORRECTED + "\n".join(f"- {error}" for error in errors)
    for i, message in reversed(list(enumerate(messages))):
        texts = [j for j, part in enumerate(message.parts) if isinstance(part, TextPart)]
        if isinstance(message, ModelResponse) and texts:
            parts = list(message.parts)
            parts[texts[-1]] = dataclasses.replace(parts[texts[-1]], content=parts[texts[-1]].content + note)
            return [*messages[:i], dataclasses.replace(message, parts=parts), *messages[i + 1:]]
    return messages


def resumable(messages: list[ModelMessage]) -> list[ModelMessage] | None:
    """能接着请求模型的历史：去掉没收完的回复，最后一条要是提问或工具结果。停在等工具执行的地方就接不上。"""
    kept = messages[:-1] if messages and _is_partial(messages[-1]) else messages
    return kept if kept and isinstance(kept[-1], ModelRequest) else None


def without_partial_calls(messages: list[ModelMessage]) -> list[ModelMessage]:
    """没收完的回复只留用户看到过的文字。调用的参数不完整，存下来的话下一轮模型会拒绝整个历史。"""
    if not messages or not _is_partial(messages[-1]):
        return messages
    texts = [part for part in messages[-1].parts if isinstance(part, TextPart) and part.content]
    return [*messages[:-1], *([dataclasses.replace(messages[-1], parts=texts)] if texts else [])]


def _is_partial(message: ModelMessage) -> bool:
    return isinstance(message, ModelResponse) and message.state == "interrupted"


class ChatService:
    def __init__(self, *, pool: AsyncConnectionPool, ids: Snowflake, store: ConversationStore, tasks: TaskManager,
                 factory: AgentFactory, memory: MemoryService, records: TaskStore, guard: InputGuard,
                 trace_mode: TraceMode, traces: TraceStore, timeout_seconds: float,
                 tracing: Tracing = DISABLED):
        self._pool = pool
        self._ids = ids
        self._store = store
        self._tasks = tasks
        self._factory = factory
        self._memory = memory
        self._records = records
        self._trace_mode = trace_mode
        self._traces = traces
        self._guard = guard
        self._tracing = tracing
        self._timeout = timeout_seconds
        self._running: set[asyncio.Task] = set()

    # ---------------------------------------------------------------- 入口
    async def ask(self, user_id: str, task_id: str, conversation_id: str, question: str, *,
                  created: bool) -> EventStream:
        if not created and await self._store.has_pending_confirm(conversation_id, user_id):
            raise ClientError("上一步操作还在等你确认，请先确认或取消")
        # 必须在写任何表之前
        await self._guard.check(user_id, None if created else conversation_id, task_id, question)
        traced = await self._trace_mode.wanted(user_id)
        active = await self._factory.create(recording=traced)
        state = await load_state(self._pool, user_id, conversation_id)
        title = await self._store.touch(conversation_id, user_id, question)
        # 必须在写入本轮提问之前
        await self._memory.ensure_cursor(user_id)
        question_id = await self._store.add_user_message(conversation_id, user_id, question)
        if active.autonomous:
            state.workspace.begin(question)
        return await self._launch(
            user_id, conversation_id, task_id, title=title, reply_to=question_id, active=active,
            history=closed_off(state.messages), workspace=state.workspace, traced=traced,
            inputs={"user_prompt": question},
        )

    async def confirm(self, user_id: str, task_id: str, conversation_id: str, message_id: str,
                      approved: bool) -> EventStream:
        card = await self._store.get_pending_confirm(conversation_id, user_id, message_id)
        state = await load_state(self._pool, user_id, conversation_id)
        if not state.pending:
            # 先结算卡片再报错，否则这个会话会一直卡在等待确认
            await self._store.settle_confirm(card, "expired")
            raise ClientError("待确认的操作已失效，请重新提问")
        traced = await self._trace_mode.wanted(user_id)
        active = await self._factory.create(recording=traced)
        # 卡片先定成终态再执行。反过来的话，执行后进程崩溃，用户还能再点一次同意
        await self._store.settle_confirm(card, "approved" if approved else "denied")
        denied = frozenset() if approved else frozenset(i for i, needs_user in state.pending.items() if needs_user)
        return await self._launch(
            user_id, conversation_id, task_id, title=card.title, reply_to=card.reply_to, active=active,
            history=state.messages, workspace=state.workspace, traced=traced,
            inputs={"deferred_tool_results": settle(state.pending, approved)}, denied=denied,
        )

    async def stop(self, user_id: str, task_id: str) -> None:
        await self._tasks.cancel_by_user(task_id, user_id)

    async def drain(self) -> None:
        """停机前等在途的运行收尾，等不到就取消。"""
        if self._running:
            _, unfinished = await asyncio.wait(self._running, timeout=_DRAIN_SECONDS)
            for task in unfinished:
                task.cancel()

    # ---------------------------------------------------------------- 运行
    async def _launch(self, user_id: str, conversation_id: str, task_id: str, **scope: Any) -> EventStream:
        stream = EventStream(self._timeout)
        run = Run(user_id, conversation_id, task_id, stream=stream, facts=RunFacts(task_id), **scope)
        stream.on_abandon(lambda: self._tasks.cancel_local(task_id))
        stream.send("meta", {"conversationId": conversation_id, "taskId": task_id})
        try:
            await self._tasks.register(task_id, user_id, run.cancel)
        except BaseException:
            await self._tasks.unregister(task_id)
            raise
        run.task = asyncio.create_task(self._execute(run))
        self._running.add(run.task)
        run.task.add_done_callback(self._running.discard)
        return stream

    async def _execute(self, run: Run) -> None:
        toolbox = run.active.toolbox
        task = self._factory.open_task(run.workspace) if run.active.autonomous and run.workspace.task else None
        # 续跑会先执行工具再请求模型，锁的状态要提前按历史算好
        deps = RunDeps(run.user_id, run.conversation_id, run.reply_to, run.facts, run.stream.send,
                       locked_tools(run.active.skills, run.history), task=task,
                       checkpoint=lambda messages: self._checkpoint(run, messages))
        citations = CitationFilter(task.ledger.sources.__contains__) if task else None
        bridge = EventBridge(run.stream.send, run.facts, toolbox,
                             holds_batch=lambda names: asks_user(names, toolbox.needs_confirm, deps.locked),
                             denied=run.denied,
                             citations=citations,
                             holds_answer=lambda: task is not None and task.holds_answer)
        kind = "ask" if "user_prompt" in run.inputs else "confirm_resume"
        root = None
        try:
            with self._tracing.run(kind, user_id=run.user_id, conversation_id=run.conversation_id,
                                   task_id=run.task_id, reply_to=run.reply_to, recording=run.traced) as span:
                root = span
                span.set_attribute("ragent.run.model", run.active.model)
                span.set_attribute("ragent.run.fingerprint", run.active.fingerprint)
                async with self._factory.tools.connected():
                    outcome = await self._drive(run, bridge, deps)
                run.settling = True
                content = await self._settle(run, bridge, outcome, task, citations)
                result = "failed" if outcome.broken else "interrupted" if run.cancelled else "completed"
                span.set_attribute("ragent.run.outcome", result)
                if task and citations and result == "completed" and not outcome.requests:
                    span.set_attribute("ragent.notes", task.trail(self._tracing, citations))
                if outcome.broken:
                    # 列表里只看得到根节点，不标的话找不出失败的对话
                    span.set_attribute("langfuse.observation.level", "ERROR")
                self._tracing.content(span, input=run.inputs.get("user_prompt"), output=content)
        except Exception:
            log.exception("Agent 运行收尾失败, taskId: %s", run.task_id)
        finally:
            await self._tasks.unregister(run.task_id)
            run.stream.close()
        if root is not None and run.traced:
            await self._save_trace(run, root, kind)
        # 用户已经拿到答复，学习失败不影响他。多数时候没攒够不用学，那就不留链路
        await self._memory.learn(run.user_id, lambda: self._tracing.run(
            "learn", user_id=run.user_id, conversation_id=run.conversation_id, task_id="", reply_to=""))

    async def _drive(self, run: Run, bridge: EventBridge, deps: RunDeps) -> Outcome:
        """跑完一轮。不管怎么结束，都要拿到到目前为止的消息，下一轮才接得上。

        模型那边出错、又还没给用户输出回答文字时，从最近的进度自动再来一次。
        """
        outcome = await self._attempt(run, bridge, deps, run.history, run.inputs)
        reached, waits = 0, list(_RETRY_SECONDS)
        while outcome.transient and not bridge.said and (messages := resumable(outcome.messages)):
            if len(messages) > reached:
                # 比上次出错时走得更远，重新计次
                reached, waits = len(messages), list(_RETRY_SECONDS)
            if not waits:
                break
            log.warning("模型出错，从最近的进度继续, taskId: %s", run.task_id)
            await asyncio.sleep(waits.pop(0))
            if run.cancelled:
                break
            bridge.discard_reply()
            if deps.task:
                deps.task.restart()
            outcome = await self._attempt(run, bridge, deps, messages, {})
        if outcome.broken:
            outcome.messages = without_partial_calls(outcome.messages)
        return outcome

    async def _attempt(self, run: Run, bridge: EventBridge, deps: RunDeps, history: list[ModelMessage],
                       inputs: dict[str, Any]) -> Outcome:
        with capture_run_messages() as captured:
            try:
                async with run.active.agent.run_stream_events(
                    message_history=history or None, deps=deps, cancellation_token=run.token,
                    usage_limits=UsageLimits(request_limit=run.active.request_limit), **inputs
                ) as events:
                    async for event in events:
                        if isinstance(event, AgentRunResultEvent):
                            output = event.result.output
                            requests = output if isinstance(output, DeferredToolRequests) else None
                            return Outcome(event.result.all_messages(), requests,
                                           tokens=event.result.usage.total_tokens or 0)
                        bridge.on_event(event)
                raise RuntimeError("事件流结束了但没有结果")
            except RunCancelled as cancelled:
                return Outcome(cancelled.all_messages())
            except asyncio.CancelledError:
                if not run.cancelled:
                    raise
                return Outcome(list(captured) or history)
            except Exception as e:
                if run.cancelled:
                    return Outcome(list(captured) or history)
                log.exception("Agent 运行异常, taskId: %s", run.task_id)
                return Outcome(list(captured) or history, broken=True, transient=isinstance(e, _TRANSIENT))

    # ---------------------------------------------------------------- 收尾
    async def _settle(self, run: Run, bridge: EventBridge, outcome: Outcome, task: TaskRun | None,
                      citations: CitationFilter | None) -> str:
        """顺序不能变：存上下文 → 存消息 → 发结束事件。

        Java 收到结束事件就会放锁，用户随即能发下一句，那时上下文和消息必须已经存好。
        返回落库的正文。
        """
        pending = pending_of(outcome.requests) if outcome.requests else {}
        if task and not outcome.requests:
            await self._conclude(run, bridge, outcome, task, citations)
        cited = citations.cited if citations else []
        if task:
            task.state.cited = cited
        saved = await self._save_state(run, SessionState(outcome.messages, pending, run.workspace))

        cards = None
        if outcome.requests:
            cards = bridge.ask_confirm([c for c in outcome.requests.approvals if pending[c.tool_call_id]])
            status = AWAITING_CONFIRM
        elif outcome.broken:
            bridge.notify_broken()
            status = INTERRUPTED
        else:
            status = INTERRUPTED if run.cancelled else NORMAL
        transcript = bridge.finish()
        message_id = await self._save_message(run, transcript, status) if saved or not cards else None

        await self._tasks.unregister(run.task_id)
        summary = {"messageId": message_id, "title": run.title, "durationMs": run.facts.settle()}
        if cards and message_id is None:
            # 卡片没存下来就没法确认，只能按中断处理
            run.stream.send("hint", {"code": "AGENT_HINT", "text": _CONFIRM_LOST_HINT})
            event, status = "finish", INTERRUPTED
        elif cards:
            event, summary = "confirm", summary | {"calls": cards}
        else:
            event = "cancel" if run.cancelled and not outcome.broken else "finish"
        if event != "confirm":
            summary["messageStatus"] = status
        run.stream.send(event, {key: value for key, value in summary.items() if value is not None})
        run.stream.send("done", DONE)
        if task:
            await self._save_record(run, task, cited, max(outcome.tokens, task.tokens))
        return transcript.content

    @staticmethod
    async def _conclude(run: Run, bridge: EventBridge, outcome: Outcome, task: TaskRun, citations: CitationFilter) -> None:
        if run.cancelled or outcome.broken:
            # 回答没写完，不算有结果，用户说继续时还能接着做
            task.state.outcome = None
            return
        if answer := bridge.final_answer():
            bridge.append(await task.closing(answer, citations))
            if task.errors:
                # 用户看到了更正，模型下一轮也得知道，不然追问时拿的还是错的那版
                outcome.messages = with_corrections(outcome.messages, task.errors)
        task.settle()

    async def _checkpoint(self, run: Run, messages: list[ModelMessage]) -> None:
        """存不下来只是少一道保险，不影响这次回答。"""
        await self._save_state(run, SessionState(messages, {}, run.workspace))

    async def _save_state(self, run: Run, state: SessionState) -> bool:
        try:
            await save_state(self._pool, run.user_id, run.conversation_id, state)
            return True
        except Exception:
            log.exception("Agent 上下文保存失败, conversationId: %s", run.conversation_id)
            return False

    async def _save_trace(self, run: Run, root: Span, kind: str) -> None:
        """只供排查，存不下来不影响用户。"""
        try:
            if trace := self._tracing.take(root):
                await self._traces.save(trace, task_id=run.task_id, user_id=run.user_id, kind=kind,
                                        conversation_id=run.conversation_id, question_id=run.reply_to)
        except Exception:
            log.exception("链路保存失败, taskId: %s", run.task_id)

    async def _save_record(self, run: Run, task: TaskRun, cited: list[str], tokens: int) -> None:
        """只供事后查看，用户已经拿到答复，存不下来不影响他。"""
        try:
            record = build_record(task.state, run.workspace.constraints, task.ledger, cited, tokens, run.facts.settle())
            await self._records.save(run.user_id, run.conversation_id, run.reply_to, record)
        except Exception:
            log.exception("任务记录保存失败, conversationId: %s", run.conversation_id)

    async def _save_message(self, run: Run, transcript: Transcript, status: str) -> str | None:
        if run.cancelled and not transcript.blocks:
            # 一个字都没输出就停了，不留空消息
            return None
        try:
            return await self._store.add_assistant_message(
                run.conversation_id, run.user_id, content=transcript.content,
                blocks=transcript.blocks, reply_to=run.reply_to, status=status, duration_ms=run.facts.settle(),
            )
        except Exception:
            log.exception("Agent 回复落库失败, conversationId: %s", run.conversation_id)
            return None
