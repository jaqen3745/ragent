"""对话的发起、确认和收尾。对应 Java 的 AgentChatServiceImpl 和 AgentRunHandle。"""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from psycopg_pool import AsyncConnectionPool
from pydantic_ai import CancellationToken, capture_run_messages
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelMessage
from pydantic_ai.run import AgentRunResultEvent
from pydantic_ai.tools import DeferredToolRequests
from pydantic_ai.usage import UsageLimits

from ragent_agent.agent.approval import asks_user, pending_of, settle
from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.factory import ActiveAgent, AgentFactory
from ragent_agent.agent.skills import locked_tools
from ragent_agent.chat.bridge import EventBridge, Transcript
from ragent_agent.chat.facts import RunFacts
from ragent_agent.chat.gate import Lease, RunGate
from ragent_agent.chat.guard import InputGuard
from ragent_agent.chat.state import SessionState, load_state, save_state
from ragent_agent.chat.store import AWAITING_CONFIRM, INTERRUPTED, NORMAL, ConversationStore
from ragent_agent.chat.stream import DONE, EventStream
from ragent_agent.chat.tasks import TaskManager
from ragent_agent.errors import ClientError
from ragent_agent.ids import Snowflake
from ragent_agent.memory.service import MemoryService
from ragent_agent.tracing import DISABLED, Tracing

log = logging.getLogger(__name__)

_GRACEFUL_CANCEL_SECONDS = 2
_DRAIN_SECONDS = 25
_CONFIRM_LOST_HINT = "系统繁忙，这一步没有执行；这条会话已无法继续，请新建会话重试"


@dataclass(eq=False)
class Run:
    user_id: str
    conversation_id: str
    task_id: str
    title: str
    reply_to: str
    active: ActiveAgent
    history: list[ModelMessage]
    # 传给 Agent 的输入：新提问，或确认结果
    inputs: dict[str, Any]
    lease: Lease
    stream: EventStream
    facts: RunFacts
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


class ChatService:
    def __init__(self, *, pool: AsyncConnectionPool, ids: Snowflake, store: ConversationStore, gate: RunGate,
                 tasks: TaskManager, factory: AgentFactory, memory: MemoryService, guard: InputGuard, timeout_seconds: float,
                 tracing: Tracing = DISABLED):
        self._pool = pool
        self._ids = ids
        self._store = store
        self._gate = gate
        self._tasks = tasks
        self._factory = factory
        self._memory = memory
        self._guard = guard
        self._tracing = tracing
        self._timeout = timeout_seconds
        self._running: set[asyncio.Task] = set()

    # ---------------------------------------------------------------- 入口
    async def ask(self, user_id: str, question: str, conversation_id: str | None) -> EventStream:
        task_id = self._ids.next_id()
        existing = conversation_id if conversation_id and conversation_id.strip() else None
        conversation = existing or self._ids.next_id()
        lease = await self._gate.acquire_run(user_id, conversation, task_id)
        try:
            if existing and await self._store.has_pending_confirm(conversation, user_id):
                raise ClientError("上一步操作还在等你确认，请先确认或取消")
            # 必须在写任何表之前
            await self._guard.check(user_id, existing, task_id, question)
            active = await self._factory.create()
            state = await load_state(self._pool, user_id, conversation)
            title = await self._store.touch(conversation, user_id, question)
            # 必须在写入本轮提问之前
            await self._memory.ensure_cursor(user_id)
            question_id = await self._store.add_user_message(conversation, user_id, question)
            return await self._launch(
                user_id, conversation, task_id, title=title, reply_to=question_id, active=active,
                history=state.messages, inputs={"user_prompt": question}, lease=lease,
            )
        except BaseException:
            await self._abort_start(task_id, lease)
            raise

    async def confirm(self, user_id: str, conversation_id: str | None, message_id: str | None,
                      approved: bool) -> EventStream:
        if not (conversation_id and conversation_id.strip() and message_id and message_id.strip()):
            raise ClientError("确认参数不完整")
        task_id = self._ids.next_id()
        lease = await self._gate.acquire_run(user_id, conversation_id, task_id)
        try:
            card = await self._store.get_pending_confirm(conversation_id, user_id, message_id)
            state = await load_state(self._pool, user_id, conversation_id)
            if not state.pending:
                # 先结算卡片再报错，否则这个会话会一直卡在等待确认
                await self._store.settle_confirm(card, "expired")
                raise ClientError("待确认的操作已失效，请重新提问")
            active = await self._factory.create()
            # 卡片先定成终态再执行。反过来的话，执行后进程崩溃，用户还能再点一次同意
            await self._store.settle_confirm(card, "approved" if approved else "denied")
            denied = frozenset() if approved else frozenset(i for i, needs_user in state.pending.items() if needs_user)
            return await self._launch(
                user_id, conversation_id, task_id, title=card.title, reply_to=card.reply_to, active=active,
                history=state.messages, inputs={"deferred_tool_results": settle(state.pending, approved)},
                denied=denied, lease=lease,
            )
        except BaseException:
            await self._abort_start(task_id, lease)
            raise

    async def stop(self, user_id: str, task_id: str) -> None:
        await self._tasks.cancel_by_user(task_id, user_id)

    async def drain(self) -> None:
        """停机前等在途的运行收尾，等不到就取消。"""
        if self._running:
            _, unfinished = await asyncio.wait(self._running, timeout=_DRAIN_SECONDS)
            for task in unfinished:
                task.cancel()

    async def _abort_start(self, task_id: str, lease: Lease) -> None:
        await self._tasks.unregister(task_id)
        await lease.release()

    # ---------------------------------------------------------------- 运行
    async def _launch(self, user_id: str, conversation_id: str, task_id: str, **scope: Any) -> EventStream:
        stream = EventStream(self._timeout)
        run = Run(user_id, conversation_id, task_id, stream=stream, facts=RunFacts(task_id), **scope)
        stream.on_abandon(lambda: self._tasks.cancel_local(task_id))
        stream.send("meta", {"conversationId": conversation_id, "taskId": task_id})
        await self._tasks.register(task_id, user_id, run.cancel)
        run.task = asyncio.create_task(self._execute(run))
        self._running.add(run.task)
        run.task.add_done_callback(self._running.discard)
        return stream

    async def _execute(self, run: Run) -> None:
        toolbox = run.active.toolbox
        # 续跑会先执行工具再请求模型，锁的状态要提前按历史算好
        deps = RunDeps(run.user_id, run.conversation_id, run.reply_to, run.facts, run.stream.send,
                       locked_tools(run.active.skills, run.history))
        bridge = EventBridge(run.stream.send, run.facts, toolbox,
                             holds_batch=lambda names: asks_user(names, toolbox.needs_confirm, deps.locked),
                             denied=run.denied)
        kind = "ask" if "user_prompt" in run.inputs else "confirm_resume"
        try:
            with self._tracing.run(kind, user_id=run.user_id, conversation_id=run.conversation_id,
                                   task_id=run.task_id, reply_to=run.reply_to) as span:
                async with self._factory.mcp.connected():
                    outcome = await self._drive(run, bridge, deps)
                run.settling = True
                content = await self._settle(run, bridge, outcome)
                result = "failed" if outcome.broken else "interrupted" if run.cancelled else "completed"
                span.set_attribute("ragent.run.outcome", result)
                self._tracing.content(span, input=run.inputs.get("user_prompt"), output=content)
        except Exception:
            log.exception("Agent 运行收尾失败, taskId: %s", run.task_id)
        finally:
            await self._tasks.unregister(run.task_id)
            await run.lease.release()
            run.stream.close()
        # 用户已经拿到答复，学习失败不影响他
        with self._tracing.run("learn", user_id=run.user_id, conversation_id=run.conversation_id, task_id="",
                               reply_to=""):
            await self._memory.learn(run.user_id)

    async def _drive(self, run: Run, bridge: EventBridge, deps: RunDeps) -> Outcome:
        """跑完一轮。不管怎么结束，都要拿到到目前为止的消息，下一轮才接得上。"""
        with capture_run_messages() as captured:
            try:
                async with run.active.agent.run_stream_events(
                    message_history=run.history or None, deps=deps, cancellation_token=run.token,
                    usage_limits=UsageLimits(request_limit=run.active.request_limit), **run.inputs
                ) as events:
                    async for event in events:
                        if isinstance(event, AgentRunResultEvent):
                            output = event.result.output
                            requests = output if isinstance(output, DeferredToolRequests) else None
                            return Outcome(event.result.all_messages(), requests)
                        bridge.on_event(event)
                raise RuntimeError("事件流结束了但没有结果")
            except RunCancelled as cancelled:
                return Outcome(cancelled.all_messages())
            except asyncio.CancelledError:
                if not run.cancelled:
                    raise
                return Outcome(list(captured) or run.history)
            except Exception:
                if run.cancelled:
                    return Outcome(list(captured) or run.history)
                log.exception("Agent 运行异常, taskId: %s", run.task_id)
                return Outcome(list(captured) or run.history, broken=True)

    # ---------------------------------------------------------------- 收尾
    async def _settle(self, run: Run, bridge: EventBridge, outcome: Outcome) -> str:
        """顺序不能变：存上下文 → 存消息 → 放锁 → 发结束事件。

        前端收到结束事件就可能立刻发下一句，那时上下文必须已经存好、锁必须已经放开。
        返回落库的正文。
        """
        pending = pending_of(outcome.requests) if outcome.requests else {}
        saved = await self._save_state(run, SessionState(outcome.messages, pending))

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
        await run.lease.release()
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
        return transcript.content

    async def _save_state(self, run: Run, state: SessionState) -> bool:
        try:
            await save_state(self._pool, run.user_id, run.conversation_id, state)
            return True
        except Exception:
            log.exception("Agent 上下文保存失败, conversationId: %s", run.conversation_id)
            return False

    async def _save_message(self, run: Run, transcript: Transcript, status: str) -> str | None:
        if run.cancelled and not transcript.blocks:
            # 一个字都没输出就停了，不留空消息
            return None
        try:
            return await self._store.add_assistant_message(
                run.conversation_id, run.user_id, content=transcript.content, thinking=transcript.thinking,
                blocks=transcript.blocks, reply_to=run.reply_to, status=status, duration_ms=run.facts.settle(),
            )
        except Exception:
            log.exception("Agent 回复落库失败, conversationId: %s", run.conversation_id)
            return None
