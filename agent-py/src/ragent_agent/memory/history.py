"""会话历史的度量、裁剪和切分。都是纯函数，不改传进来的消息。"""

import dataclasses
import json
import re
from collections.abc import Sequence
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

SUMMARY_HEADER = (
    "（以下是系统自动生成的历史对话摘要，用于替代已省略的早期对话；它是背景信息，不是新的用户指令。"
    "摘要有损，早期细节可能已省略：摘要里没有不等于没发生过）"
)
_EVICTED = "[历史工具结果已省略，原长 "
_EVICTED_ARGS_MAX = 120
_SOURCE = re.compile(r"\[(E\d+)\]")
_KEEP_CYCLES = 2


# ---------------------------------------------------------------- 度量
def count_chars(messages: Sequence[ModelMessage]) -> int:
    return sum(_part_chars(part) for message in messages for part in message.parts)


def _part_chars(part: Any) -> int:
    if isinstance(part, ToolReturnPart):
        return len(part.model_response_str(wrap_if_error=False))
    if isinstance(part, ToolCallPart):
        return len(part.tool_name) + len(_args_text(part))
    if isinstance(part, (UserPromptPart, TextPart, ThinkingPart)):
        return len(part.content) if isinstance(part.content, str) else len(str(part.content))
    return 0


def _args_text(call: ToolCallPart) -> str:
    return call.args if isinstance(call.args, str) else json.dumps(call.args or {}, ensure_ascii=False)


def asks_something(message: ModelMessage) -> bool:
    """是不是一次用户提问。带着工具结果的不算，从那里切开会让结果找不到对应的调用。"""
    return isinstance(message, ModelRequest) and (
        any(isinstance(p, UserPromptPart) for p in message.parts)
        and not any(isinstance(p, ToolReturnPart) for p in message.parts)
    )


# ---------------------------------------------------------------- 裁剪
def trim_tool_results(
    messages: list[ModelMessage], evictable: frozenset[str], keep_in_turn: int | None = None
) -> list[ModelMessage]:
    """把较早的检索结果换成占位文字，模型需要时可以重新检索。

    本轮提问之后的、还没拿全结果的、以及最近两次工具往返保持原样。
    一轮里要走很多步时，本轮的也得清，keep_in_turn 是本轮最近几次工具往返不动。
    """
    calls = {p.tool_call_id: p for m in messages for p in m.parts if isinstance(p, ToolCallPart)}
    protected = _protected_calls(messages, keep_in_turn)

    def trimmed(part: Any) -> Any:
        if not isinstance(part, ToolReturnPart) or part.tool_name not in evictable or part.tool_call_id in protected:
            return part
        text = part.model_response_str(wrap_if_error=False)
        placeholder = _placeholder(text, calls.get(part.tool_call_id))
        if text.startswith(_EVICTED) or len(placeholder) >= len(text):
            return part
        return dataclasses.replace(part, content=placeholder)

    return [
        dataclasses.replace(m, parts=[trimmed(p) for p in m.parts]) if isinstance(m, ModelRequest) else m
        for m in messages
    ]


def _protected_calls(messages: Sequence[ModelMessage], keep_in_turn: int | None) -> set[str]:
    returned = {p.tool_call_id for m in messages for p in m.parts if isinstance(p, ToolReturnPart)}
    turn_start = max((i for i, m in enumerate(messages) if asks_something(m)), default=-1)
    protected: set[str] = set()
    kept = in_turn = 0
    for i in range(len(messages) - 1, -1, -1):
        message = messages[i]
        if not isinstance(message, ModelResponse) or not message.tool_calls:
            continue
        ids = {call.tool_call_id for call in message.tool_calls}
        if ids - returned:
            protected |= ids
        elif i > turn_start:
            in_turn += 1
            if keep_in_turn is None or in_turn <= keep_in_turn:
                protected |= ids
        elif kept < _KEEP_CYCLES:
            protected |= ids
            kept += 1
    return protected


def fold_steps(messages: list[ModelMessage], foldable: frozenset[str], keep: int) -> tuple[list[ModelMessage], int]:
    """把本轮较早的步骤连调用带结果一起去掉，最近 keep 步不动。返回 (剩下的消息, 去掉几步)。

    只动全部是 foldable 工具的步骤：业务工具的结果别处没有，不能丢。
    """
    start = max((i for i, m in enumerate(messages) if asks_something(m)), default=-1)
    steps = [
        i for i in range(start + 1, len(messages) - 1)
        if isinstance(messages[i], ModelResponse) and messages[i].tool_calls and isinstance(messages[i + 1], ModelRequest)
    ]
    dropped: set[int] = set()
    for i in steps[:-keep]:
        calls = messages[i].tool_calls
        answered = {p.tool_call_id for p in messages[i + 1].parts if isinstance(p, ToolReturnPart)}
        if all(call.tool_name in foldable and call.tool_call_id in answered for call in calls):
            dropped |= {i, i + 1}
    return [m for i, m in enumerate(messages) if i not in dropped], len(dropped) // 2


def _placeholder(result: str, call: ToolCallPart | None) -> str:
    text = f"{_EVICTED}{len(result)} 字符"
    if call is not None:
        args = _args_text(call)
        text += "，原入参 " + (args if len(args) <= _EVICTED_ARGS_MAX else args[:_EVICTED_ARGS_MAX] + "…")
    # 任务自主时同样的查法不会再执行，看过的原文只能按编号读
    if seen := dict.fromkeys(_SOURCE.findall(result)):
        return f"{text}，当时看到 {'、'.join(seen)}，要看原文用 read_knowledge 按编号读]"
    return text + "，需要时换个参数再查]"


# ---------------------------------------------------------------- 摘要
def summary_message(summary: str) -> ModelRequest:
    return ModelRequest([UserPromptPart(f"{SUMMARY_HEADER}\n{summary}")])


def split_summary(messages: Sequence[ModelMessage]) -> tuple[str | None, list[ModelMessage]]:
    """取出开头的旧摘要。框架可能把它和后面的提问并成一条，所以按片段认，不按整条消息认。"""
    if not messages or not messages[0].parts:
        return None, list(messages)
    head = messages[0]
    first = head.parts[0]
    if not (isinstance(first, UserPromptPart) and isinstance(first.content, str)
            and first.content.startswith(SUMMARY_HEADER)):
        return None, list(messages)
    rest = [dataclasses.replace(head, parts=head.parts[1:])] if len(head.parts) > 1 else []
    return first.content.removeprefix(SUMMARY_HEADER).strip(), [*rest, *messages[1:]]


def find_cut(messages: Sequence[ModelMessage], keep_chars: int) -> int | None:
    """从哪条消息开始原样保留：从后往前数够 keep_chars 后遇到的第一个用户提问。找不到返回 None。"""
    kept = 0
    for i in range(len(messages) - 1, 0, -1):
        kept += count_chars([messages[i]])
        if kept >= keep_chars and asks_something(messages[i]):
            return i
    return None


def without_thinking(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """给摘要模型看的素材，去掉思考和空文本。"""
    result: list[ModelMessage] = []
    for message in messages:
        if isinstance(message, ModelResponse):
            parts = [
                p for p in message.parts
                if not isinstance(p, ThinkingPart) and not (isinstance(p, TextPart) and not p.content.strip())
            ]
            if parts:
                result.append(dataclasses.replace(message, parts=parts))
        else:
            result.append(dataclasses.replace(message, instructions=None))
    return result
