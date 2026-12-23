"""歧义引导：问题对得上多个同名分类时，先请用户选，不去检索。"""

import json
import logging
import re
from collections.abc import Sequence

from ragent_agent.llm.router import FAST, ModelRouter
from ragent_agent.llm.text import render_prompt, strip_code_fence
from ragent_agent.retrieval.types import IntentNode, ScoredIntent, SubQuestion

log = logging.getLogger(__name__)

# 对应 Java 正则的 \p{Punct}：ASCII 标点
_NOISE = re.compile(r"[!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~\s]+")
_MIN_NAME = 2


async def detect_ambiguity(
    router: ModelRouter, question: str, subs: Sequence[SubQuestion], nodes: dict[str, IntentNode], max_options: int
) -> str | None:
    """返回请用户选择的提示；没有歧义返回 None。"""
    if len(subs) != 1 or len(subs[0].intents) < 2:
        return None
    topic, conflicts = _find_conflicts(question, subs[0].intents, nodes)
    if topic is None or not await _confirm(router, question, conflicts):
        return None
    options = "\n".join(f"{i}) {c.node.full_path}" for i, c in enumerate(conflicts[:max_options], 1))
    return render_prompt("guidance-prompt", {"topic_name": topic, "options": options})


def _find_conflicts(
    question: str, ranked: Sequence[ScoredIntent], nodes: dict[str, IntentNode]
) -> tuple[str | None, list[ScoredIntent]]:
    primary = ranked[0]
    primary_path = _path(primary.node, nodes)
    asked = _simplify(question)
    topic, conflicts = None, [primary]
    for other in ranked[1:]:
        name = _shared_name(primary_path, _path(other.node, nodes), asked)
        if name is not None:
            conflicts.append(other)
            topic = topic or name
    return topic, conflicts


def _shared_name(left: list[IntentNode], right: list[IntentNode], asked: str) -> str | None:
    leaf = _simplify(left[-1].name)
    if len(leaf) >= _MIN_NAME and leaf == _simplify(right[-1].name):
        return left[-1].name
    # 共同的上级是同一批节点，不算重名，只比较分叉之后的部分
    common = 0
    while common < min(len(left), len(right)) and left[common].id == right[common].id:
        common += 1
    others = {_simplify(node.name) for node in right[common:]}
    for node in left[common:]:
        name = _simplify(node.name)
        if len(name) >= _MIN_NAME and name in others and name in asked:
            return node.name
    return None


def _path(node: IntentNode, nodes: dict[str, IntentNode]) -> list[IntentNode]:
    path, seen = [node], {node.id}
    while (parent := nodes.get(path[0].parent_id or "")) and parent.id not in seen:
        seen.add(parent.id)
        path.insert(0, parent)
    return path


def _simplify(name: str) -> str:
    return _NOISE.sub("", name.strip().lower())


async def _confirm(router: ModelRouter, question: str, conflicts: Sequence[ScoredIntent]) -> bool:
    """名字相同不一定有歧义，再让模型判断一次。判断不了就当没有歧义，照常检索。"""
    prompt = render_prompt(
        "guidance-ambiguity-check", {"question": question, "candidates": "\n".join(map(_describe, conflicts))}
    )
    try:
        messages = [{"role": "user", "content": prompt}]
        raw = await router.chat(messages, FAST, purpose="ambiguity_check", temperature=0.1, top_p=0.3)
        data = json.loads(strip_code_fence(raw))
        return isinstance(data, dict) and str(data.get("ambiguous")).lower() == "true"
    except Exception as e:  # noqa: BLE001
        log.warning("歧义判断失败，照常检索, 原因: %s", e or type(e).__name__)
        return False


def _describe(scored: ScoredIntent) -> str:
    node = scored.node
    line = f"- 意图ID: {node.id}, 名称: {node.name}, 完整路径: {node.full_path}"
    if node.description and node.description.strip():
        line += f", 说明: {node.description}"
    return f"{line}, 匹配分数: {scored.score:.2f}"
