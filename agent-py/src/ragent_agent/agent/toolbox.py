"""一次运行用到的工具。

业务工具 = 意图树里配置的 MCP 节点 ∩ 现在能用的工具。
"""

import json
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import RunContext, Tool
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ToolCallPart, ToolReturn
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from ragent_agent.agent.approval import GuardedToolset
from ragent_agent.agent.business import BusinessTool
from ragent_agent.agent.deps import RunDeps
from ragent_agent.agent.skills import (
    LOAD_SKILL,
    LOAD_SKILL_DISPLAY,
    Skill,
    describe_skills,
    open_skill,
    skill_schema,
)
from ragent_agent.knowledge.space import WEAK_NOTE, KnowledgeSpace
from ragent_agent.memory.service import MemoryService, Status
from ragent_agent.retrieval.render import render_evidence
from ragent_agent.retrieval.types import IntentNode
from ragent_agent.task.tools import BROWSE, FINISH, NOTE, PLAN, READ, RELATED, SEARCH, TaskTool

log = logging.getLogger(__name__)

SEARCH_DISPLAY = "知识库检索"
SEARCH_FAILED = "这次没查成，是系统的问题，不代表没有资料。可以原样再查一次"
SEARCH_EMPTY = "未在知识库中检索到与该问题相关的内容。"
FLUSH_MEMORY = "flush_memory"
FLUSH_MEMORY_DISPLAY = "记忆整理"
_RESERVED = {SEARCH, READ, BROWSE, RELATED, PLAN, NOTE, FINISH, LOAD_SKILL, FLUSH_MEMORY}


@dataclass(frozen=True)
class ToolInfo:
    display_name: str
    needs_confirm: bool = False
    # 参数名 → 展示标签，按 schema 声明顺序
    labels: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Toolbox:
    toolset: AbstractToolset[RunDeps]
    infos: dict[str, ToolInfo]
    # 全部工具的名称、说明和参数，用来判断两次运行给模型的工具是不是一样
    manifest: str = ""

    def knows(self, name: str) -> bool:
        return name in self.infos

    def display_name(self, name: str) -> str:
        info = self.infos.get(name)
        return info.display_name if info else name

    def needs_confirm(self, name: str) -> bool:
        info = self.infos.get(name)
        return info is not None and info.needs_confirm

    def confirm_call(self, call: ToolCallPart) -> dict[str, Any]:
        """确认卡片上的一项。没填的可选参数不展示，schema 没声明的参数排在后面，保证用户看得全。"""
        args = call.args_as_dict()
        labels = self.infos[call.tool_name].labels
        fields = [
            {"name": name, "label": labels.get(name, name), "value": text}
            for name in dict.fromkeys([*labels, *args])
            if (text := _display(args.get(name)))
        ]
        card: dict[str, Any] = {
            "toolCallId": call.tool_call_id,
            "name": call.tool_name,
            "displayName": self.display_name(call.tool_name),
        }
        if fields:
            card["fields"] = fields
        if args:
            card["arguments"] = json.dumps(args, ensure_ascii=False, indent=4)
        return card


class ToolboxBuilder:
    def __init__(self) -> None:
        self._tools: list[Tool[RunDeps]] = []
        self._infos: dict[str, ToolInfo] = {}

    def _add(self, name: str, description: str, schema: dict[str, Any], run: Any, info: ToolInfo, *,
             sequential: bool = False) -> None:
        self._tools.append(Tool.from_schema(run, name, description, schema, takes_ctx=True, sequential=sequential))
        self._infos[name] = info

    def add_task(self, tools: Iterable[TaskTool]) -> None:
        """任务自主的一组工具，其中的检索代替 add_search。"""
        for tool in tools:
            self._add(tool.name, tool.description, tool.schema, tool.run, ToolInfo(tool.display_name),
                      sequential=tool.sequential)

    def add_search(self, space: KnowledgeSpace, description: str, *, include_doc_name: bool = True) -> None:
        """没有任务自主时用的检索，不登记来源。"""
        async def search_knowledge(ctx: RunContext[RunDeps], **args: Any) -> str:
            query = args.get("query")
            if not isinstance(query, str) or not query.strip():
                raise ToolFailed("工具参数 query 不能为空")
            keywords = args.get("keywords")
            words = [word for word in keywords if isinstance(word, str)] if isinstance(keywords, list) else []
            try:
                found = await space.search(query, words)
            except Exception as e:
                # 返回值会进模型上下文，不能带出内部地址、SQL 之类的细节
                log.exception("知识库检索工具异常")
                raise ToolFailed(SEARCH_FAILED) from e
            if not found.chunks:
                return SEARCH_EMPTY
            evidence = render_evidence(found.chunks, found.rules, include_doc_name=include_doc_name)
            return f"{WEAK_NOTE}\n{evidence}" if found.weak else evidence

        schema = {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "用于检索知识库的完整独立问题，一次只查一件事"},
                "keywords": {"type": "array", "items": {"type": "string"},
                             "description": "正文里应该出现的词，如人名、编号、专有名词"},
            },
            "required": ["query"],
            "additionalProperties": False,
        }
        self._add(SEARCH, description, schema, search_knowledge, ToolInfo(SEARCH_DISPLAY))

    def add_memory(self, memory: MemoryService, description: str) -> None:
        async def flush_memory(ctx: RunContext[RunDeps], **args: Any) -> str:
            outcome = await memory.flush(ctx.deps.user_id, ctx.deps.question_message_id)
            # 后面几步要按整理后的记忆回答
            ctx.deps.memories = await memory.recall(ctx.deps.user_id)
            if outcome.status is not Status.COMMITTED:
                raise ToolFailed(outcome.describe())
            return outcome.describe()

        schema = {"type": "object", "properties": {}, "additionalProperties": False}
        self._add(FLUSH_MEMORY, description, schema, flush_memory, ToolInfo(FLUSH_MEMORY_DISPLAY))

    def add_skills(self, skills: Sequence[Skill]) -> None:
        async def load_skill(ctx: RunContext[RunDeps], **args: Any) -> ToolReturn:
            return open_skill(skills, args.get("skill_code"))

        self._add(LOAD_SKILL, describe_skills(skills), skill_schema(skills), load_skill, ToolInfo(LOAD_SKILL_DISPLAY))

    def add_business(self, nodes: Sequence[IntentNode], available: Mapping[str, BusinessTool]) -> None:
        for node in sorted(nodes, key=lambda n: n.mcp_tool_id or ""):
            tool = available.get(node.mcp_tool_id or "")
            if tool is None or tool.name in _RESERVED:
                log.warning("意图树配置的工具没有挂载，现在用不了或者和内置工具重名: %s", node.mcp_tool_id)
                continue
            self._add_business(node, tool)

    def _add_business(self, node: IntentNode, tool: BusinessTool) -> None:
        title = node.name.strip() or tool.name

        async def call(ctx: RunContext[RunDeps], **args: Any) -> str:
            task = ctx.deps.task
            try:
                text = await tool.call(args, ctx.deps.user_id)
            except ToolFailed:
                if task:
                    task.record_failure(tool.name, args)
                raise
            if task:
                task.record_result(tool.name, title, args, text)
            return text

        # 没有明确声明只读的，一律当写操作要用户确认
        info = ToolInfo(
            title,
            needs_confirm=node.require_confirm or not tool.read_only,
            labels={name: _title(spec, name) for name, spec in tool.schema.get("properties", {}).items()},
        )
        description = node.description if node.description and node.description.strip() else tool.description
        self._add(tool.name, description, tool.schema, call, info)

    def build(self) -> Toolbox:
        box = Toolbox(FunctionToolset(self._tools), self._infos)
        manifest = json.dumps(
            [[t.name, t.description, t.function_schema.json_schema] for t in self._tools], ensure_ascii=False, sort_keys=True)
        return Toolbox(GuardedToolset(box.toolset, needs_confirm=box.needs_confirm), self._infos, manifest)


def _title(spec: Any, name: str) -> str:
    title = spec.get("title") if isinstance(spec, dict) else None
    return title if isinstance(title, str) and title.strip() else name


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
