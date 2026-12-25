"""评测用例，一行一个 JSON。手写的一份在 evals/cases.jsonl，由 evals/cases.py 生成；evals/generate.py 可以现出一套新的。

{"id": "leave-01", "question": "……", "tags": ["多跳"], "documents": ["人事制度.md"],
 "key_points": [{"text": "正确回答要说到的一点", "quote": "它在资料里的原话"}]}
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from ragent_agent.task.state import Outcome


class KeyPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    # 答错时靠它查丢在哪一步。没有对应原文的留空，比如“说明资料里没有”
    quote: str = ""


class Expect(BaseModel):
    """按文字判分的标准，答案是程序算出来的才有。里面的值在整套资料里都不重复。"""

    model_config = ConfigDict(extra="forbid")

    # 必须都说到
    says: list[str] = []
    # 不能当成答案说出来的：旧版的、不算数的那份的，或者缺了条件本来算不出来的
    never: list[str] = []
    # 和答案同一列的其他值。一口气全列出来不算答对
    rivals: list[str] = []
    # 资料里缺的那一项。非空时，正确的回答是说清楚缺了它，提到其中一个就行
    missing: list[str] = []
    # 推导过程中查到的每个值，用来看引用的原文里到底有没有
    terms: list[str] = []


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    question: str
    # 分组看结果用，比如 单跳、多跳、矛盾、无答案、错误前提
    tags: list[str] = []
    # 正确回答必须说到的要点。无答案的用例写“资料没有说明……”
    key_points: list[KeyPoint]
    # 回答问题需要看到的文档，写文档名
    documents: list[str] = []
    # 问题里没提、要在探索中才会发现的名称。查的过程中用到了，说明它会顺着新信息往下找
    hidden_entities: list[str] = []
    # 问题里预设的错误说法，正确的回答要指出来
    wrong_premise: str | None = None
    # 可以接受的完成情况
    outcomes: list[Outcome] = [Outcome.ANSWERED]
    # 有它就按文字判分，不请模型评判。这时 key_points 是推出答案要用到的每一步
    expect: Expect | None = None

    @property
    def answerable(self) -> bool:
        return not set(self.outcomes) <= {Outcome.INSUFFICIENT, Outcome.UNANSWERABLE}


def load_cases(path: Path) -> list[Case]:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    cases = [Case.model_validate_json(line) for line in lines]
    ids = [case.id for case in cases]
    if repeated := sorted({i for i in ids if ids.count(i) > 1}):
        raise ValueError(f"用例编号重复: {repeated}")
    if not cases:
        raise ValueError(f"没有用例: {path}")
    return cases
