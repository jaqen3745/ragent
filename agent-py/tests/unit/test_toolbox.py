import json

import pytest
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ModelMessagesTypeAdapter, ModelRequest, ToolCallPart, ToolReturnPart

from ragent_agent.agent.mcp import CALL_FAILED, McpServers, RemoteTool
from ragent_agent.agent.skills import (
    Skill,
    describe_skills,
    locked_tools,
    open_skill,
    with_resident_skills,
)
from ragent_agent.agent.toolbox import ToolboxBuilder
from ragent_agent.config import McpServer
from ragent_agent.retrieval.types import IntentNode

SKILLS = [
    Skill("buy", "选购", "要买东西", "手册一", ("create_order", "shared")),
    Skill("change", "变更", "要改订单", "手册二", ("cancel_order", "shared")),
]


def node(tool: str, *, confirm: bool = False, name: str = "展示名", description: str | None = None) -> IntentNode:
    return IntentNode(tool, name, None, name, description, mcp_tool_id=tool, require_confirm=confirm)


def remote(name: str, *, read_only: bool, properties: dict | None = None, client=None) -> RemoteTool:
    return RemoteTool(name, "服务端说明", {"type": "object", "properties": properties or {}}, read_only, client)


def build(nodes, tools):
    builder = ToolboxBuilder()
    builder.add_business(nodes, {t.name: t for t in tools})
    return builder.build()


# ---------------------------------------------------------------- 目录
@pytest.mark.parametrize(("read_only", "configured", "asks"), [
    (True, False, False), (True, True, True), (False, False, True), (False, True, True),
])
def test_confirm_unless_declared_read_only(read_only, configured, asks):
    box = build([node("t", confirm=configured)], [remote("t", read_only=read_only)])
    assert box.needs_confirm("t") is asks


def test_only_configured_and_available_tools_are_mounted():
    box = build(
        [node("a"), node("missing"), node("search_knowledge")],
        [remote("a", read_only=True), remote("not_configured", read_only=True), remote("search_knowledge", read_only=True)],
    )
    assert list(box.infos) == ["a"]
    assert box.display_name("a") == "展示名"
    assert box.display_name("other") == "other"


def test_confirm_card_shows_every_filled_argument():
    properties = {"b": {"title": "乙"}, "a": {}, "empty": {"title": "没填"}}
    box = build([node("t")], [remote("t", read_only=False, properties=properties)])
    card = box.confirm_call(ToolCallPart("t", {"extra": [1], "a": 2, "b": " x ", "empty": ""}, tool_call_id="c"))
    assert card["fields"] == [
        {"name": "b", "label": "乙", "value": "x"},
        {"name": "a", "label": "a", "value": "2"},
        # schema 里没有的参数也要让用户看到
        {"name": "extra", "label": "extra", "value": "[1]"},
    ]
    assert json.loads(card["arguments"])["extra"] == [1]
    bare = box.confirm_call(ToolCallPart("t", None, tool_call_id="c"))
    assert "fields" not in bare and "arguments" not in bare


# ---------------------------------------------------------------- 技能
def test_tools_unlock_when_any_of_their_skills_is_loaded():
    assert locked_tools(SKILLS, []) == {"create_order", "cancel_order", "shared"}
    loaded = open_skill(SKILLS, " change ")
    message = ModelRequest([ToolReturnPart("load_skill", loaded.return_value, "c", metadata=loaded.metadata)])
    # 要能经得起存库再读回
    history = ModelMessagesTypeAdapter.validate_json(ModelMessagesTypeAdapter.dump_json([message]))
    assert locked_tools(SKILLS, history) == {"create_order"}


@pytest.mark.parametrize("code", [None, "", 3, "unknown"])
def test_open_skill_rejects_bad_codes(code):
    with pytest.raises(ToolFailed):
        open_skill(SKILLS, code)


def test_skill_texts():
    assert describe_skills(SKILLS).endswith("- buy（选购）：要买东西\n- change（变更）：要改订单")
    assert with_resident_skills("人设", []) == "人设"
    assert "手册一\n\n---\n\n技能「变更」" in with_resident_skills("人设", SKILLS)


# ---------------------------------------------------------------- MCP
class BrokenClient:
    async def __aenter__(self):
        raise ConnectionError("http://10.0.0.1:9099 拒绝连接")

    async def __aexit__(self, *args):
        pass


async def test_connection_details_never_reach_the_model():
    with pytest.raises(ToolFailed) as e:
        await remote("t", read_only=True, client=BrokenClient()).call({}, "u")
    assert e.value.message == CALL_FAILED


async def test_unreachable_server_only_loses_its_own_tools():
    servers = McpServers([McpServer(name="down", url="http://127.0.0.1:1")])
    assert await servers.discover() == {}
    async with servers.connected():
        pass
