"""术语归一化、改写和拆分子问题。"""

import json
import logging
import re
from dataclasses import dataclass

from ragent_agent.llm.router import FAST, ModelRouter
from ragent_agent.llm.text import load_prompt, strip_code_fence

log = logging.getLogger(__name__)

_SENTENCE_END = re.compile(r"[?？。；;\n]+")


@dataclass(frozen=True)
class Rewritten:
    question: str
    sub_questions: tuple[str, ...]


def normalize_terms(text: str, mappings: list[tuple[str, str]]) -> str:
    for source, target in mappings:
        text = _replace_term(text, source, target)
    return text


def _replace_term(text: str, source: str, target: str) -> str:
    """已经是目标词的不再替换，避免“年休”→“年休假”时把“年休假”变成“年休假假”。"""
    out, at = [], 0
    while (hit := text.find(source, at)) >= 0:
        out += [text[at:hit], target]
        at = hit + (len(target) if text.startswith(target, hit) else len(source))
    return "".join(out) + text[at:]


async def rewrite(router: ModelRouter, question: str) -> Rewritten:
    """不传对话历史：主 Agent 给的查询已经消解过指代。模型失败就用原问题。"""
    fallback = Rewritten(question, (question,))
    messages = [
        {"role": "system", "content": load_prompt("user-question-rewrite")},
        {"role": "user", "content": question},
    ]
    try:
        raw = await router.chat(messages, FAST, purpose="query_rewrite", temperature=0.1, top_p=0.3)
        return _parse(raw) or fallback
    except Exception as e:  # noqa: BLE001
        log.warning("查询改写失败，使用归一化后的问题, 原因: %s", e or type(e).__name__)
        return fallback


def _parse(raw: str) -> Rewritten | None:
    data = json.loads(strip_code_fence(raw))
    if not isinstance(data, dict):
        return None
    question = str(data.get("rewrite") or "").strip()
    if not question:
        return None
    subs = data.get("sub_questions")
    parts = [s.strip() for s in subs if isinstance(s, str) and s.strip()] if isinstance(subs, list) else []
    return Rewritten(question, tuple(parts) or (question,))


def split_by_rule(question: str) -> Rewritten:
    """关闭改写时按标点拆。"""
    parts = [p.strip() for p in _SENTENCE_END.split(question) if p.strip()]
    subs = tuple(p if p.endswith(("？", "?")) else p + "？" for p in parts)
    return Rewritten(question, subs or (question,))
