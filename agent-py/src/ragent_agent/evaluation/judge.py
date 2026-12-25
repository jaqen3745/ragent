"""请模型按参考要点评判回答。评判时不告诉它是哪种方式答的。

评判模型要先考过再用：拿二十条人工核对过的回答比一遍。小模型会把说到了的判成没说到，
实测 qwen3.7-flash 和人工差 6/20，qwen4-35b-a3b 差 1/20。
"""

import json

from pydantic import BaseModel

from ragent_agent.evaluation.cases import Case
from ragent_agent.llm.router import STANDARD, ModelRouter
from ragent_agent.llm.text import load_prompt, strip_code_fence


class Verdict(BaseModel):
    covered: list[bool]
    wrong: list[str]
    admits_limit: bool
    refuses: bool
    on_goal: bool
    premise_corrected: bool | None = None


async def judge(router: ModelRouter, case: Case, answer: str, model_id: str | None = None) -> Verdict:
    """model_id 是 ai.chat.candidates 里的编号，不传用 standard 档。"""
    material = {
        "question": case.question, "key_points": [point.text for point in case.key_points],
        "wrong_premise": case.wrong_premise, "answer": answer,
    }
    messages = [
        {"role": "system", "content": load_prompt("eval-judge")},
        {"role": "user", "content": json.dumps(material, ensure_ascii=False)},
    ]
    if model_id:
        raw = (await router.complete(messages, purpose="eval_judge", model_id=model_id)).text
    else:
        raw = await router.chat(messages, STANDARD, purpose="eval_judge", temperature=0)
    verdict = Verdict.model_validate_json(strip_code_fence(raw))
    if len(verdict.covered) != len(case.key_points):
        raise ValueError(f"评判给出 {len(verdict.covered)} 个要点的结果，应该是 {len(case.key_points)} 个")
    return verdict
