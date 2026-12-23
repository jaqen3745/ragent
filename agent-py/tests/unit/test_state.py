import json

import pytest
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    UserPromptPart,
)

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


def test_unknown_version_is_rejected():
    with pytest.raises(ValueError):
        parse_state({"version": 2, "messages": [], "pending": {}})


def test_persona_is_not_stored():
    state = SessionState(messages=[ModelRequest(parts=[UserPromptPart("你好")], instructions="很长的人设")])
    assert "人设" not in dump_state(state)
    # 不能改到正在用的那份
    assert state.messages[0].instructions == "很长的人设"
