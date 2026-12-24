"""让模型判断该记什么、改什么、忘什么。只管判断，合不合法由代码校验。"""

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from psycopg_pool import AsyncConnectionPool
from pydantic_ai.messages import ModelRequest, SystemPromptPart, UserPromptPart

from ragent_agent.agent.plain_model import PlainModel
from ragent_agent.agent.prompts import MEMORY_EXTRACTION, load_prompts
from ragent_agent.llm.text import fill, strip_code_fence
from ragent_agent.memory.edit import CONTENT_MAX, Decision, InvalidDecision, MemoryItem
from ragent_agent.memory.repository import StoredMessage


class MemoryJudge:
    def __init__(self, pool: AsyncConnectionPool, model: PlainModel, memory_max: int):
        self._pool = pool
        self._model = model
        self._memory_max = memory_max

    async def judge_request(
        self, active: Sequence[MemoryItem], request: StoredMessage,
        background: Sequence[StoredMessage], later: Sequence[StoredMessage],
    ) -> tuple[list[Decision], str]:
        """只针对这一条请求。later 是之后又说的话，用来避免把已经改口的内容记回去。"""
        return await self._ask(
            {"memories": _items(active), "background": _views(background), "request": _view(request),
             "later": _views(later)},
            [request], "memory_judge_flush",
        )

    async def judge_batch(
        self, active: Sequence[MemoryItem], messages: Sequence[StoredMessage], background: Sequence[StoredMessage]
    ) -> tuple[list[Decision], str]:
        return await self._ask(
            {"memories": _items(active), "background": _views(background), "messages": _views(messages)}, messages,
            "memory_judge_background",
        )

    async def _ask(
        self, material: dict[str, Any], sources: Sequence[StoredMessage], purpose: str
    ) -> tuple[list[Decision], str]:
        template = (await load_prompts(self._pool)).get(MEMORY_EXTRACTION)
        if not template:
            raise ValueError("长期记忆抽取的提示词为空")
        prompt = fill(template, {"memory_max_chars": str(self._memory_max)})
        request = ModelRequest([SystemPromptPart(prompt), UserPromptPart(json.dumps(material, ensure_ascii=False))])
        return parse_judgement(await self._model.complete([request], "low", purpose), sources)


def parse_judgement(raw: str, sources: Sequence[StoredMessage]) -> tuple[list[Decision], str]:
    try:
        data = json.loads(strip_code_fence(raw))
    except ValueError:
        raise InvalidDecision("输出不是 JSON") from None
    decisions = data.get("decisions") if isinstance(data, dict) else None
    explanation = _text(data.get("explanation")) if isinstance(data, dict) else None
    if not isinstance(decisions, list) or explanation is None:
        raise InvalidDecision("输出缺少 decisions 或 explanation")
    by_id = {message.id: message for message in sources}
    return [_decision(item, by_id) for item in decisions], explanation


def _decision(item: Any, sources: dict[str, StoredMessage]) -> Decision:
    if not isinstance(item, dict):
        raise InvalidDecision("决策不是对象")
    action = str(item.get("action") or "").strip().upper()
    target, content = _text(item.get("id")), _text(item.get("content"))
    source = sources.get(str(item.get("sourceMessageId")))
    if source is None:
        raise InvalidDecision("决策的来源不是本次可以引用的用户消息")
    if action not in ("ADD", "UPDATE", "DELETE"):
        raise InvalidDecision(f"未知动作: {action}")
    if action != "ADD" and target is None:
        raise InvalidDecision(f"{action} 缺少 id")
    if action != "DELETE" and content is None:
        raise InvalidDecision(f"{action} 缺少 content")
    if content and len(content) > CONTENT_MAX:
        raise InvalidDecision(f"单条记忆超过 {CONTENT_MAX} 字")
    fact = MemoryItem(None, "" if action == "DELETE" else content or "", source.id, source.create_time)
    return Decision(action, fact, None if action == "ADD" else target)


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _time(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S.") + f"{value.microsecond // 1000:03d}"


def _items(items: Sequence[MemoryItem]) -> list[dict[str, Any]]:
    return [
        {"id": i.id, "content": i.content, "sourceMessageId": i.source_message_id, "expressedAt": _time(i.expressed_at)}
        for i in items
    ]


def _views(messages: Sequence[StoredMessage]) -> list[dict[str, Any]]:
    return [_view(m) for m in messages if m.content.strip()]


def _view(message: StoredMessage) -> dict[str, Any]:
    return {
        "messageId": message.id, "conversationId": message.conversation_id, "speaker": message.role,
        "time": _time(message.create_time), "text": message.content,
    }
