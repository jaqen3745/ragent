"""收尾前另外请模型核对：原话是不是真的撑得起结论。

找得到原话只说明没有编造，不说明讲的是同一件事。主 Agent 容易偏向自己的判断，所以换一次不带上下文的调用来看。
"""

import json
import logging
from dataclasses import dataclass
from typing import Literal

from ragent_agent.llm.router import STANDARD, ModelRouter
from ragent_agent.llm.text import load_prompt, strip_code_fence
from ragent_agent.task.ledger import Ledger
from ragent_agent.task.state import Quote, TaskState

log = logging.getLogger(__name__)

_CONTEXT_MAX = 1200
_BATCH_MAX = 30


@dataclass(frozen=True)
class _Item:
    claim_id: str
    relation: Literal["support", "against"]
    quote: Quote


class ClaimVerifier:
    def __init__(self, router: ModelRouter):
        self._router = router

    async def check(self, state: TaskState, ledger: Ledger) -> list[str]:
        """把核对结果写回引用上，返回撑不起结论的说明。核对不了就跳过，不能因此卡住整个任务。"""
        items = _unchecked(state)
        if not items:
            return []
        material = [
            {
                "n": n, "claim": state.claims[item.claim_id].text, "relation": item.relation,
                "quote": item.quote.quote, "document": ledger.sources[item.quote.source].title,
                "context": ledger.excerpt(item.quote.source, _CONTEXT_MAX),
            }
            for n, item in enumerate(items, 1)
        ]
        messages = [
            {"role": "system", "content": load_prompt("claim-verify")},
            {"role": "user", "content": json.dumps(material, ensure_ascii=False)},
        ]
        try:
            raw = await self._router.chat(messages, STANDARD, purpose="claim_verify", temperature=0)
            verdicts = _parse(raw)
        except Exception as e:  # noqa: BLE001
            log.warning("依据核对失败，按没核对处理, 原因: %s", e or type(e).__name__)
            return []
        failures = []
        for n, item in enumerate(items, 1):
            if n not in verdicts:
                continue
            holds, reason = verdicts[n]
            item.quote.verdict = "holds" if holds else "fails"
            if not holds:
                side = "支持" if item.relation == "support" else "反驳"
                failures.append(f"{item.quote.source} {side}不了 {item.claim_id}：{reason or '讲的不是同一件事'}")
        return failures


def _unchecked(state: TaskState) -> list[_Item]:
    items = [
        _Item(claim.id, relation, quote)
        for claim in state.claims.values() if not claim.withdrawn
        for relation, quotes in (("support", claim.support), ("against", claim.against))
        for quote in quotes if quote.verdict == "unchecked"
    ]
    return items[:_BATCH_MAX]


def _parse(raw: str) -> dict[int, tuple[bool, str]]:
    data = json.loads(strip_code_fence(raw))
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise TypeError("核对结果不是预期的 JSON 结构")
    return {
        item["n"]: (item["holds"], str(item.get("reason") or "").strip())
        for item in results
        if isinstance(item, dict) and isinstance(item.get("n"), int) and isinstance(item.get("holds"), bool)
    }
