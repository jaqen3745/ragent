"""收尾前另外请模型核对：依据是不是真的撑得起结论，推断推得对不对。

找得到原话只说明没有编造，不说明讲的是同一件事。主 Agent 容易偏向自己的判断，所以换一次不带上下文的调用来看。
用的是主模型：小模型会把算对的判成算错，Agent 就得白绕几步去改。
"""

import json
import logging
from typing import Any

from pydantic_ai.messages import ModelRequest, SystemPromptPart, UserPromptPart

from ragent_agent.agent.plain_model import PlainModel
from ragent_agent.llm.text import load_prompt, strip_code_fence
from ragent_agent.task.ledger import Ledger
from ragent_agent.task.state import Claim, TaskState

log = logging.getLogger(__name__)

_CONTEXT_MAX = 1200
_BATCH_MAX = 30
_VERDICTS = ("yes", "partly", "no")


class ClaimVerifier:
    def __init__(self, model: PlainModel):
        self._model = model

    async def check(self, state: TaskState, ledger: Ledger) -> tuple[list[str], list[str]]:
        """把核对结果写回结论上，返回 (对不上的, 只撑得起一部分的)。核对不了就跳过，不能因此卡住整个任务。"""
        claims = [c for c in state.claims.values() if not c.replaced_by and c.verdict == "unchecked" and (c.support or c.based_on)]
        claims = claims[:_BATCH_MAX]
        if not claims:
            return [], []
        material = json.dumps([_material(c, state, ledger) for c in claims], ensure_ascii=False)
        request = ModelRequest([SystemPromptPart(load_prompt("claim-verify")), UserPromptPart(material)])
        try:
            verdicts = _parse(await self._model.complete([request], "off", "claim_verify"))
        except Exception as e:  # noqa: BLE001
            log.warning("依据核对失败，按没核对处理, 原因: %s", e or type(e).__name__)
            return [], []
        wrong, partly = [], []
        for claim in claims:
            verdict, reason = verdicts.get(claim.id, ("unchecked", ""))
            claim.verdict = verdict
            if verdict == "no":
                wrong.append(f"{claim.id} 的依据撑不起它：{reason or '讲的不是同一件事'}")
            elif verdict == "partly":
                partly.append(f"{claim.id} 的依据只写了一部分：{reason or '其余的没有写'}")
        return wrong, partly


def _material(claim: Claim, state: TaskState, ledger: Ledger) -> dict[str, Any]:
    return {
        "id": claim.id, "claim": claim.text,
        "quotes": [
            {"quote": q.quote, "document": ledger.sources[q.source].title, "context": ledger.excerpt(q.source, _CONTEXT_MAX)}
            for q in claim.support
        ],
        "premises": [state.claims[i].text for i in claim.based_on],
    }


def _parse(raw: str) -> dict[str, tuple[Any, str]]:
    data = json.loads(strip_code_fence(raw))
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        raise TypeError("核对结果不是预期的 JSON 结构")
    return {
        str(item["id"]): (item["verdict"], str(item.get("reason") or "").strip())
        for item in results if isinstance(item, dict) and "id" in item and item.get("verdict") in _VERDICTS
    }
