"""把 Pydantic AI 的事件变成前端事件和落库的块。

发出去的和存下来的必须是同一份，否则用户刷新页面前后看到的不一样。
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic_ai.messages import (
    AgentStreamEvent,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelResponseRejectedEvent,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ThinkingPartDelta,
    ToolCallPart,
)

from ragent_agent.chat.facts import RunFacts
from ragent_agent.clock import block_time, now_ms
from ragent_agent.task.citations import CitationFilter

TOOL_RESULT_MAX = 64_000
INTERRUPTED_NOTICE = (
    "回复到这里中断了。如果上面有提交类操作，请先到对应业务系统核对是否生效，确认没生效再重新提问"
)
Block = dict[str, Any]


class ToolView(Protocol):
    """展示工具要用的信息，由工具目录提供。"""

    def knows(self, name: str) -> bool: ...

    def display_name(self, name: str) -> str: ...

    def confirm_call(self, call: ToolCallPart) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Transcript:
    """一次运行落库的内容。"""

    content: str
    blocks: list[Block]


class EventBridge:
    def __init__(self, send: Callable[[str, Any], None], facts: RunFacts, tools: ToolView,
                 holds_batch: Callable[[list[str]], bool], denied: frozenset[str] = frozenset(),
                 citations: CitationFilter | None = None, holds_answer: Callable[[], bool] = lambda: False):
        self._send = send
        self._facts = facts
        self._tools = tools
        # 这一批里有没有要用户确认的调用。有的话整批都不执行，不能报 running
        self._holds_batch = holds_batch
        # 用户刚拒绝的调用。没有执行过，不报事件，状态已经写在确认卡片那条消息上
        self._denied = denied
        # 去掉回答里指向不存在来源的引用
        self._citations = citations
        # 现在写的回答能不能直接给用户。还没核对过的先扣住，核对通过或发现只是调工具前的一句话再放出来
        self._holds_answer = holds_answer
        self._held: list[str] = []
        self.blocks: list[Block] = []
        self._open_text: Block | None = None
        self._pieces: list[str] = []
        self._unsent_seals: list[Block] = []
        # 模型刚发起、还没开始执行的调用
        self._proposed: list[str] = []
        self._tool_blocks: dict[str, Block] = {}
        # 正在执行的一批：调用 ID → 结果，全部回来后按调用顺序一起报
        self._batch: dict[str, FunctionToolResultEvent | None] = {}
        self._batch_id: str | None = None
        # 从上一批工具跑完到现在，有没有给用户输出过回答文字
        self.said = False

    # ---------------------------------------------------------------- 事件
    def on_event(self, event: AgentStreamEvent) -> None:
        match event:
            case PartStartEvent(part=TextPart(content=text)) | PartDeltaEvent(delta=TextPartDelta(content_delta=text)):
                self._on_text("answer", text)
            case PartStartEvent(part=ThinkingPart(content=text)):
                self._on_text("reasoning", text)
            case PartDeltaEvent(delta=ThinkingPartDelta(content_delta=text)):
                self._on_text("reasoning", text or "")
            case PartStartEvent(part=ToolCallPart() as call):
                self._on_tool_proposed(call)
            case FunctionToolCallEvent(part=call):
                self._on_tool_started(call)
            case FunctionToolResultEvent():
                self._on_tool_result(event)
            case ModelResponseRejectedEvent():
                # 核对没通过，模型会接着做，这段回答作废
                self._held = []
        self._flush_seals()

    def _on_text(self, kind: str, text: str) -> None:
        # PostgreSQL 存不了 NUL 字符
        text = text.replace("\x00", "")
        if not text:
            return
        if kind == "answer" and self._holds_answer():
            self._held.append(text)
            return
        # 先开块再过滤：整段都被扣下时也要记住现在在写回答，封口前才放得出来
        self._append_text(kind, "", streamed=True)
        if kind == "answer" and self._citations:
            text = self._citations.feed(text)
        self._emit_text(kind, text)

    def _emit_text(self, kind: str, text: str) -> None:
        if text:
            self._pieces.append(text)
            self.said = self.said or kind == "answer"
            self._send("message", {"type": kind, "delta": text})

    def _release_held(self) -> None:
        if self._citations and self._open_text and self._open_text["kind"] == "answer":
            self._emit_text("answer", self._citations.flush())

    def release_answer(self) -> None:
        """扣住的回答可以给用户看了。"""
        text, self._held = "".join(self._held), []
        if text:
            self._append_text("answer", "", streamed=True)
            self._emit_text("answer", self._citations.feed(text) if self._citations else text)

    def _on_tool_proposed(self, call: ToolCallPart) -> None:
        self.release_answer()
        self._seal_text()
        block = self._add_tool_block(call, "pending")
        self._proposed.append(call.tool_name)
        self._send("block", self._progress(block))

    def _on_tool_started(self, call: ToolCallPart) -> None:
        if call.tool_call_id in self._denied or (self._proposed and self._holds_batch(self._proposed)):
            return
        self._seal_text()
        if not self._batch:
            self._batch_id = self._facts.next_batch()
            self._proposed = []
        # 确认后续跑的那轮没有“模型发起调用”这一步，块在这里补
        block = self._tool_blocks.get(call.tool_call_id) or self._add_tool_block(call, "running")
        block["status"] = "running"
        block["batchId"] = self._batch_id
        self._batch[call.tool_call_id] = None
        self._send("block", self._progress(block))

    def _on_tool_result(self, event: FunctionToolResultEvent) -> None:
        call_id = event.part.tool_call_id
        if call_id not in self._batch:
            return
        self._batch[call_id] = event
        if all(self._batch.values()):
            for finished in self._batch.values():
                self._send("block", self._progress(self._close_tool(finished)))
            self._batch, self.said = {}, False

    def discard_reply(self) -> None:
        """这次回复没收完，要重新来。里面已经发起、还没执行的调用标成中断。"""
        self._held = []
        self._seal_text()
        for block in self._tool_blocks.values():
            if block["status"] == "pending":
                block["status"] = "interrupted"
                self._send("block", self._progress(block))
        self._proposed = []
        self._flush_seals()

    # ---------------------------------------------------------------- 收尾
    def ask_confirm(self, calls: list[ToolCallPart]) -> list[dict[str, Any]]:
        """追加确认卡片，同批调用全部改成 awaiting，返回卡片内容。"""
        self._seal_text()
        cards = [self._tools.confirm_call(call) for call in calls]
        for block in self._tool_blocks.values():
            if block["status"] == "pending":
                block["status"] = "awaiting"
        self.blocks.append({"kind": "confirm", "at": block_time(), "status": "pending", "calls": cards})
        return cards

    def final_answer(self) -> str:
        """刚写完的回答，不含调工具之前说的话。没有在写回答时为空。"""
        self.release_answer()
        if not self._open_text or self._open_text["kind"] != "answer":
            return ""
        self._release_held()
        return "".join(self._pieces)

    def append(self, text: str) -> None:
        """在刚写完的回答后面接上系统写的内容，和正文一起发出、一起落库。"""
        self._emit_text("answer", text.replace("\x00", ""))

    def notify_broken(self) -> None:
        """出错提示单独成块：这是系统在说话，不能混进模型的回答。"""
        self._append_text("error", INTERRUPTED_NOTICE, streamed=False)
        self._send("message", {"type": "error", "delta": INTERRUPTED_NOTICE})

    def finish(self) -> Transcript:
        """收口所有还开着的块，补发事件，返回要落库的内容。"""
        self._seal_text()
        returned = []
        for call_id, block in self._tool_blocks.items():
            if block["status"] not in ("pending", "running"):
                continue
            # 整批没跑完就停了：已经返回的按它自己的结果收，没返回的算中断
            if event := self._batch.get(call_id):
                returned.append(self._close_tool(event))
            else:
                block["status"] = "interrupted"
                self._apply_times(block)
        self._flush_seals()
        for block in returned:
            self._send("block", self._progress(block))
        kept = [b for b in self.blocks if b["kind"] in ("tool", "confirm") or b["text"].strip()]
        answer, error = self._text_of("answer"), self._text_of("error")
        content = "\n\n".join(text for text in (answer, error) if text.strip()) if error else answer
        return Transcript(content, kept)

    # ---------------------------------------------------------------- 文本块
    def _append_text(self, kind: str, text: str, *, streamed: bool) -> None:
        if self._open_text is None or self._open_text["kind"] != kind:
            self._seal_text()
            self._open_text = {"kind": kind, "at": block_time()}
            if streamed:
                self._open_text["startedAt"] = now_ms()
            self.blocks.append(self._open_text)
        self._pieces.append(text)

    def _seal_text(self) -> None:
        block = self._open_text
        if block is None:
            return
        self._release_held()
        block["text"] = "".join(self._pieces)
        self._open_text, self._pieces = None, []
        if "startedAt" in block:
            block["endedAt"] = now_ms()
            block["durationMs"] = block["endedAt"] - block["startedAt"]
            self._unsent_seals.append(block)

    def _flush_seals(self) -> None:
        """封口事件不带正文，并且要排在触发封口的那个事件之后。"""
        for block in self._unsent_seals:
            self._send("block", {key: value for key, value in block.items() if key != "text"})
        self._unsent_seals = []

    def _text_of(self, kind: str) -> str:
        return "".join(block["text"] for block in self.blocks if block["kind"] == kind)

    # ---------------------------------------------------------------- 工具块
    def _add_tool_block(self, call: ToolCallPart, status: str) -> Block:
        block = {
            "kind": "tool",
            "at": block_time(),
            "name": call.tool_name,
            "displayName": self._tools.display_name(call.tool_name),
            "status": status,
            "toolCallId": call.tool_call_id,
            "callIndex": self._facts.tool(call.tool_call_id).index,
        }
        self.blocks.append(block)
        self._tool_blocks[call.tool_call_id] = block
        return block

    def _close_tool(self, event: FunctionToolResultEvent) -> Block:
        part = event.part
        block = self._tool_blocks[part.tool_call_id]
        block["status"] = {"success": "done", "interrupted": "interrupted"}.get(part.outcome, "failed")
        text = part.model_response_str(wrap_if_error=False).replace("\x00", "")[:TOOL_RESULT_MAX]
        if not self._tools.knows(part.tool_name):
            # 框架给模型的提示里列了全部工具名，不展示给用户
            text = f"Error: Tool not found: {part.tool_name}"
        if text:
            block["result"] = text
        self._apply_times(block)
        return block

    def _apply_times(self, block: Block) -> None:
        """没进过工具体的调用没有起止时刻。"""
        fact = self._facts.tool(block["toolCallId"])
        if fact.started_at is not None and fact.ended_at is not None:
            block["startedAt"], block["endedAt"] = fact.started_at, fact.ended_at
            block["durationMs"] = fact.ended_at - fact.started_at

    @staticmethod
    def _progress(block: Mapping[str, Any]) -> Block:
        data = dict(block)
        if data["status"] in ("done", "failed", "denied", "interrupted"):
            data["ok"] = data["status"] == "done"
        return data

