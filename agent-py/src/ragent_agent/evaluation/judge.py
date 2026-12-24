"""请模型按参考要点评判回答。评判时不告诉它是哪种方式答的。"""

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


async def judge(router: ModelRouter, case: Case, answer: str) -> Verdict:
    material = {
        "question": case.question, "key_points": case.key_points, "wrong_premise": case.wrong_premise, "answer": answer,
    }
    messages = [
        {"role": "system", "content": load_prompt("eval-judge")},
        {"role": "user", "content": json.dumps(material, ensure_ascii=False)},
    ]
    raw = await router.chat(messages, STANDARD, purpose="eval_judge", temperature=0)
    verdict = Verdict.model_validate_json(strip_code_fence(raw))
    if len(verdict.covered) != len(case.key_points):
        raise ValueError(f"评判给出 {len(verdict.covered)} 个要点的结果，应该是 {len(case.key_points)} 个")
    return verdict
