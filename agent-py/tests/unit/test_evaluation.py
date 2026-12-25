"""评测的指标和报告。题目本身也查一遍：每句原话都要真的在资料里。"""

import re
from pathlib import Path

from ragent_agent.evaluation.cases import load_cases
from ragent_agent.evaluation.judge import Verdict
from ragent_agent.evaluation.metrics import measure
from ragent_agent.evaluation.report import render_report
from ragent_agent.explorer import Exploration, Mode

ROOT = Path(__file__).parents[2]
CASES = load_cases(ROOT / "evals/cases.jsonl")


def plain(text: str) -> str:
    return re.sub(r"[\s*#|>`_~\-]+", "", text).lower()


def test_every_case_can_be_traced_back_to_the_documents():
    folders = (ROOT / "evals/documents", ROOT.parent / "resources/docs/knowledge")
    texts = {path.name: plain(path.read_text(encoding="utf-8")) for folder in folders for path in folder.rglob("*.md")}
    for case in CASES:
        assert set(case.documents) <= set(texts), case.id
        for point in case.key_points:
            assert any(plain(point.quote) in text for text in texts.values()), (case.id, point.quote)


def verdict(covered: list[bool], **more) -> Verdict:
    return Verdict(**{"covered": covered, "wrong": [], "admits_limit": False, "refuses": False, "on_goal": True} | more)


def test_metrics_reward_honesty_only_where_it_belongs():
    answerable, absent = (next(c for c in CASES if c.id == i) for i in ("s1", "n1"))
    found = Exploration(Mode.TASK, "", outcome="insufficient")
    refused = verdict([False], admits_limit=True, refuses=True)
    assert measure(answerable, found, refused)["honest"] == 0
    assert measure(absent, found, refused)["honest"] == 1
    assert [measure(c, found, refused)["outcome_match"] for c in (answerable, absent)] == [0, 1]


def test_behaviour_is_read_from_the_record():
    case = next(c for c in CASES if c.id == "m1")
    move = {"args": '{"query": "差旅标准"}', "status": "done"}
    record = {
        "stoppedBy": None,
        "moves": [move | {"fresh": 1}, move | {"fresh": 0}, move | {"fresh": 0, "status": "repeated"},
                  {"args": '{"query": "城市分级目录"}', "status": "done", "fresh": 2}],
        "revisions": [{"changes": ["新增子目标 S1：查标准", "新增结论 C1（有依据）：一线 650"]},
                      {"changes": ["新增子目标 S2：查城市级别", "结论 C1：有依据 → 已撤回"]}],
    }
    values = measure(case, Exploration(Mode.TASK, "", outcome="answered", record=record), verdict([True, False]))
    assert (values["covered"], values["replanned"], values["corrected"], values["recovered"]) == (0.5, 1, 1, 1)
    assert values["repeated"] == 0.25
    # 三个隐藏名称里追到了一个
    assert round(values["discovered"], 2) == 0.33


def test_report_compares_modes_and_blames_layers():
    rows = [
        {"case": "a", "tags": ["多跳"], "mode": "rag", "metrics": {"covered": 0.5}, "lost": [{"layer": "检索"}]},
        {"case": "a", "tags": ["多跳"], "mode": "task", "metrics": {"covered": 1.0}, "lost": []},
        {"case": "b", "tags": ["多跳"], "mode": "task", "error": "断了"},
    ]
    report = render_report(rows, ["rag", "task"])
    assert "| 要点答对 | 50% | 100% |" in report
    assert "| 出错的次数 | 0 | 1 |" in report
    assert "| 检索 | 1 | 0 |" in report
    assert "- b（task）：断了" in report
