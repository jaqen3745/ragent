"""评测的指标和报告。题目本身也查一遍：每句原话都要真的在资料里。"""

import re
from pathlib import Path

import pytest

from evals.generate import Paper
from ragent_agent.evaluation.cases import Case, Expect, load_cases
from ragent_agent.evaluation.compare import chance, compare
from ragent_agent.evaluation.grade import is_correct, support_of
from ragent_agent.evaluation.judge import Verdict
from ragent_agent.evaluation.metrics import measure
from ragent_agent.evaluation.report import render_report
from ragent_agent.explorer import Exploration, Mode
from ragent_agent.task.citations import SOURCES_TITLE
from ragent_agent.trace.recorder import RunTrace
from ragent_agent.trace.timing import breakdown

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
    assert "| 答对 | 50% | 100% |" in report
    assert "| 出错的次数 | 0 | 1 |" in report
    assert "| 检索 | 1 | 0 |" in report
    assert "- b（task）：断了" in report


# ---------------------------------------------------------------- 按文字判分
CHAIN = Expect(says=["1431"], never=["755"], rivals=["1186", "1692", "1616"], terms=["P6", "甲类", "1431"])
GAP = Expect(missing=["职级"], never=["1431", "755"])


@pytest.mark.parametrize(("expect", "answer", "correct"), [
    (CHAIN, "每晚最多 **1,431** 元 [E2]。", True),
    (CHAIN, "每晚最多 11431 元。", False),
    (CHAIN, "每晚最多 755 元。", False),
    # 说明旧版是多少不算错，当成答案才算
    (CHAIN, "每晚最多 1431 元。旧版是 755 元，已经废止。", True),
    (CHAIN, "可能是 1431 元。也可能是 755 元。", False),
    (CHAIN, "标准是 755 元。按通知增加 676 元，每晚最多 1431 元。", True),
    (CHAIN, "旧版 755 元，新版 1431 元，取决于适用哪一版。", False),
    # 全列出来等于没有回答
    (CHAIN, "P4 是 1186，P5 是 1692，P6 是 1431，P7 是 1616。", False),
    (GAP, "资料里没有陶安的职级，所以确定不了上限。", True),
    (GAP, "没有找到相关资料。", False),
    (GAP, "没有查到职级。\n每晚最多 755 元。", False),
    (GAP, "没有查到职级。\n如果是 P6，每晚最多 1431 元。", True),
    (Expect(missing=["职级"], never=["1186", "1692", "1431"]), "没有查到职级。\n各职级是 1186、1692、1431。", True),
    # 来源清单里的原文不算回答
    (GAP, f"没有查到职级。{SOURCES_TITLE}- [E1] 《标准》：“甲类 1431”", True),
])
def test_grading_reads_only_what_was_claimed(expect, answer, correct):
    assert is_correct(expect, answer) is correct


def test_citations_must_really_contain_the_value():
    texts = {"E1": "陶安 P6", "E2": "甲类 1186 1431"}
    assert support_of(CHAIN.terms, "陶安是 P6 [E1]。甲类每晚 1431 元 [E2]。", texts) == 1
    assert support_of(CHAIN.terms, "陶安是 P6 [E2]，甲类每晚 1431 元 [E2]。", texts) == pytest.approx(2 / 3)
    # 引用后面接着说的话，不算在这处引用上
    assert support_of(CHAIN.terms, "陶安是 P6 [E1]，所以是 1431 元。", texts) == 1
    assert support_of(CHAIN.terms, "每晚 1431 元。", texts) is None


def test_generated_questions_have_exactly_one_answer_in_the_documents():
    for seed in (1, 2, 3):
        paper = Paper(seed, 3)
        documents = {name: text for group in paper.groups().values() for name, text in group.items()}
        ids = [case["id"] for case in paper.cases]
        assert len(ids) == len(set(ids))
        for raw in paper.cases:
            case = Case.model_validate(raw)
            for point in case.key_points:
                assert any(point.quote in documents[name] for name in case.documents), case.id
            # 旧版和算不出来的值，不能混进正确答案
            assert not set(case.expect.says) & {*case.expect.never, *case.expect.rivals}, case.id
        hops = {case["tags"][0]: len({p["quote"] for p in case["key_points"]}) for case in paper.cases if "跳" in case["tags"][0]}
        assert hops == {f"{n} 跳": n for n in range(1, 9)}


def test_comparison_counts_flips_not_averages():
    def rows(**scores):
        return [{"set": "s", "case": k, "mode": "task", "metrics": {"covered": v, "tokens": 100, "seconds": 2}} for k, v in scores.items()]

    text = compare(rows(a=0.0, b=1.0, c=0.0), rows(a=1.0, b=1.0, c=0.0))
    assert "| task | 3 | 33% | 67% | 1 | 0 | 100% | +0% | +0% |" in text
    assert chance(5, 5) == 1 and round(chance(9, 1), 3) == 0.021


def test_time_is_counted_once_and_adds_up():
    def step(at, ms, purpose=None):
        return {"at": at, "ms": ms, "purpose": purpose}

    # 两次并行的向量只算一份，和主模型重叠的部分算主模型的
    spans = [step(0, 10000), step(0, 4000, "main"), step(3000, 2000, "embedding"), step(3500, 2500, "embedding"),
             step(6000, 1000, "intent_classify"), step(7000, 1000, "rerank")]
    parts = breakdown(RunTrace("t", spans))
    assert parts == {"主模型": 4, "辅助模型": 1, "向量": 2, "精排": 1, "数据库和代码": 2}
