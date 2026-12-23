"""意图识别：判断子问题属于哪些知识库分类。识别失败当作没有意图，走全局检索。"""

import asyncio
import json
import logging
from collections.abc import Sequence

from ragent_agent.llm.router import STANDARD, ModelRouter
from ragent_agent.llm.text import render_prompt, strip_code_fence
from ragent_agent.retrieval.types import IntentNode, ScoredIntent, SubQuestion

log = logging.getLogger(__name__)

MIN_SCORE = 0.35
MAX_INTENTS = 3

_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "intent_classification",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "results": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "score": {"type": "number", "minimum": 0, "maximum": 1},
                            "reason": {"type": "string"},
                        },
                        "required": ["id", "score", "reason"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["results"],
            "additionalProperties": False,
        },
    },
}


async def classify_all(
    router: ModelRouter, questions: Sequence[str], leaves: Sequence[IntentNode]
) -> list[SubQuestion]:
    if not leaves:
        return [SubQuestion(q) for q in questions]
    prompt = render_prompt("intent-classifier", {"intent_list": _describe(leaves)})
    by_id = {node.id: node for node in leaves}
    return await asyncio.gather(*(_classify(router, q, prompt, by_id) for q in questions))


async def _classify(router: ModelRouter, question: str, prompt: str, by_id: dict[str, IntentNode]) -> SubQuestion:
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
    try:
        raw = await router.chat(messages, STANDARD, purpose="intent_classify", temperature=0.1, top_p=0.3,
                                response_format=_RESPONSE_FORMAT)
        scored = _parse(raw, by_id)
    except Exception as e:  # noqa: BLE001
        log.warning("意图识别失败，按没有意图处理, 原因: %s", e or type(e).__name__)
        return SubQuestion(question)
    return SubQuestion(question, tuple(s for s in scored if s.score >= MIN_SCORE)[:MAX_INTENTS])


def _describe(leaves: Sequence[IntentNode]) -> str:
    blocks = []
    for node in leaves:
        lines = [f"- id={node.id}", f"  path={node.full_path}", f"  description={node.description}", "  type=KB"]
        if node.examples:
            lines.append(f"  examples={' / '.join(node.examples)}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _parse(raw: str, by_id: dict[str, IntentNode]) -> list[ScoredIntent]:
    data = json.loads(strip_code_fence(raw))
    items = data.get("results") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise TypeError("意图识别的输出不是预期的 JSON 结构")
    best: dict[str, float] = {}
    for item in items:
        if not isinstance(item, dict) or "id" not in item or "score" not in item:
            continue
        node_id = str(item["id"])
        if node_id not in by_id:
            log.warning("模型返回了未知的意图节点, 已跳过: %s", node_id)
            continue
        best[node_id] = max(best.get(node_id, float("-inf")), float(item["score"]))
    return sorted((ScoredIntent(by_id[i], s) for i, s in best.items()), key=lambda s: -s.score)
