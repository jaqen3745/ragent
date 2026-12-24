"""术语归一化、改写和拆分子问题。"""

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass

import regex

from ragent_agent.llm.router import FAST, ModelRouter
from ragent_agent.llm.text import load_prompt, strip_code_fence

log = logging.getLogger(__name__)

_SENTENCE_END = re.compile(r"[?？。；;\n]+")

# 关键词映射的匹配类型，1 是精确匹配，出现就替换。和 Java 的 QueryTermMappingAdminServiceImpl 一致
PREFIX, REGEX, WHOLE_WORD = 2, 3, 4
_TERM_TIMEOUT_SECONDS = 0.05


@dataclass(frozen=True)
class Rewritten:
    question: str
    sub_questions: tuple[str, ...]


def normalize_terms(text: str, mappings: Iterable[tuple[str, str, int]]) -> str:
    """按顺序逐条替换，后一条接着前一条的结果。写错的、太慢的正则跳过，不能因为一条配置让用户问不了问题。"""
    for source, target, kind in mappings:
        try:
            # 目标词原样填入，不当成替换模板；空匹配不算
            text = _term_pattern(source, target, kind).sub(
                lambda hit, target=target: target if hit[0] else "", text, timeout=_TERM_TIMEOUT_SECONDS
            )
        except (regex.error, TimeoutError) as e:
            log.warning("跳过关键词映射“%s”: %s", source, e or "匹配超时")
    return text


def _term_pattern(source: str, target: str, kind: int) -> regex.Pattern:
    word = regex.escape(source)
    if kind == REGEX:
        word = f"(?:{source})"
    elif kind == WHOLE_WORD:
        # 不用 \b：它把汉字也当单词的一部分，“用AI写”里的 AI 就匹配不到了
        word = f"(?<![A-Za-z0-9_]){word}(?![A-Za-z0-9_])"
    # 先认目标词：已经是目标词的原样留下，避免“年休”→“年休假”时把“年休假”变成“年休假假”
    either = f"{regex.escape(target)}|{word}"
    return regex.compile(rf"\A(?:{either})" if kind == PREFIX else either)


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
