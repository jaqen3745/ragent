import json

import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel

from ragent_agent.chat.service import closed_off, with_corrections
from ragent_agent.chat.state import SessionState, dump_state, parse_state


def test_round_trip_keeps_thinking_and_pending():
    state = SessionState(
        messages=[
            ModelRequest(parts=[UserPromptPart("提交工单")]),
            ModelResponse(
                parts=[
                    ThinkingPart("想一想", id="reasoning_content", provider_name="deepseek"),
                    ToolCallPart("submit_ticket", {"title": "x"}, tool_call_id="c1"),
                ]
            ),
        ],
        pending={"c1": True},
    )
    restored = parse_state(json.loads(dump_state(state)))
    assert restored.pending == {"c1": True}
    assert restored.messages == state.messages


def test_nul_is_dropped_but_escaped_text_survives():
    text = "a\x00b 字面量 \\u0000 c"
    dumped = dump_state(SessionState(messages=[ModelResponse(parts=[TextPart(text)])]))
    assert parse_state(json.loads(dumped)).messages[0].text == "ab 字面量 \\u0000 c"


def test_persona_is_not_stored():
    state = SessionState(messages=[ModelRequest(parts=[UserPromptPart("你好")], instructions="很长的人设")])
    assert "人设" not in dump_state(state)
    # 不能改到正在用的那份
    assert state.messages[0].instructions == "很长的人设"


def stranded() -> list:
    """确认后进程没了：调了工具，没有结果，卡片也结掉了。"""
    return [
        ModelRequest(parts=[UserPromptPart("提交工单")]),
        ModelResponse(parts=[ToolCallPart("submit_ticket", {}, tool_call_id="c1")]),
    ]


async def test_a_history_left_without_results_can_take_a_new_question():
    async def reply(messages, info):
        return ModelResponse(parts=[TextPart("好的")])

    agent = Agent(FunctionModel(reply))
    with pytest.raises(UserError, match="unprocessed tool calls"):
        await agent.run("继续", message_history=stranded())
    history = closed_off(stranded())
    assert "可能已经生效" in history[-1].parts[0].content
    result = await agent.run("继续", message_history=history)
    assert result.output == "好的"


def test_a_complete_history_is_left_alone():
    history = [ModelRequest(parts=[UserPromptPart("你好")]), ModelResponse(parts=[TextPart("在")])]
    assert closed_off(history) == history


def test_corrections_reach_the_history():
    history = [
        ModelRequest(parts=[UserPromptPart("年假几天")]),
        ModelResponse(parts=[ThinkingPart("想"), TextPart("10 天")]),
    ]
    amended = with_corrections(history, ["应为 12 天"])
    assert amended[-1].parts[1].content.startswith("10 天\n\n（系统核对后附注") and "- 应为 12 天" in amended[-1].parts[1].content
    # 原来那份不动
    assert history[-1].parts[1].content == "10 天"
