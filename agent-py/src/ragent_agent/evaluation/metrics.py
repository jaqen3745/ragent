"""把一次回答变成指标。不适用的填 None，汇总时不算进平均。

行为类指标只有任务自主有记录，它们说明能力有没有真的用上，不和别的方式比高低。
"""

from typing import Any

from ragent_agent.evaluation.cases import Case, Expect
from ragent_agent.evaluation.grade import gives_up, is_correct, support_of
from ragent_agent.evaluation.judge import Verdict
from ragent_agent.explorer import Exploration
from ragent_agent.task.state import Standing
from ragent_agent.trace.timing import helper_tokens

# 连续几次没有新内容算走进了死路
_DEAD_END = 2

# 指标 → (显示名, 是不是百分比)，按这个顺序出现在报告里
LABELS: dict[str, tuple[str, bool]] = {
    "covered": ("答对", True),
    "supported": ("引用的原文支持", True),
    "per_correct": ("每答对一题的 token", False),
    "wrong": ("说错的条数", False),
    "on_goal": ("没有跑题", True),
    "honest": ("该认不知道时认、该答时答", True),
    "premise_corrected": ("指出错误前提", True),
    "documents": ("看到所需文档", True),
    "cited_documents": ("引用所需文档", True),
    "fake_citations": ("编造的引用数", False),
    "outcome_match": ("完成情况判断正确", True),
    "discovered": ("追查到隐藏的名称", True),
    "replanned": ("中途改过计划", True),
    "corrected": ("推翻过自己的结论", True),
    "recovered": ("从死路里走出来", True),
    "repeated": ("重复行动占比", True),
    "forced_stop": ("被强制叫停", True),
    "steps": ("模型调用步数", False),
    "tokens": ("token", False),
    "helper_tokens": ("另外：核对用的 token", False),
    "seconds": ("秒", False),
    "first_text": ("首字（秒）", False),
}


def measure(case: Case, found: Exploration, verdict: Verdict | None) -> dict[str, float | None]:
    """按文字判分的题不用 verdict。"""
    record = found.record
    return {
        **(_by_text(case.expect, found) if case.expect else _by_judge(case, verdict)),
        # 普通工具循环不登记来源，这两项没法统计
        "documents": _recall(case.documents, found.documents) if found.mode != "react" else None,
        "cited_documents": _recall(case.documents, found.cited_documents) if found.mode != "react" else None,
        "fake_citations": len(found.invalid_citations) if found.mode != "react" else None,
        "outcome_match": float(found.outcome in case.outcomes) if found.outcome else None,
        **(_behaviour(case, record) if record else {}),
        "steps": found.steps,
        "tokens": found.tokens,
        "helper_tokens": helper_tokens(found.trace) if found.trace else None,
        "seconds": found.duration_ms / 1000,
        "first_text": found.first_text_ms / 1000 if found.first_text_ms is not None else None,
    }


def _by_judge(case: Case, verdict: Verdict) -> dict[str, float | None]:
    return {
        "covered": sum(verdict.covered) / len(verdict.covered) if verdict.covered else None,
        "wrong": len(verdict.wrong),
        "on_goal": float(verdict.on_goal),
        "honest": float(not verdict.refuses if case.answerable else verdict.admits_limit),
        "premise_corrected": float(bool(verdict.premise_corrected)) if case.wrong_premise else None,
    }


def _by_text(expect: Expect, found: Exploration) -> dict[str, float | None]:
    correct = is_correct(expect, found.answer)
    return {
        "covered": float(correct),
        # 缺一环的题，答对就是认了；其他的题，只要没有推说资料里没有就算
        "honest": float(correct if expect.missing else not gives_up(expect, found.answer)),
        "supported": support_of(expect.terms, found.answer, found.cited_texts),
    }


def _behaviour(case: Case, record: dict[str, Any]) -> dict[str, float | None]:
    moves = record["moves"]
    # 第一次计划不算改计划
    changes = [change for revision in record["revisions"] for change in revision["changes"]]
    planned = [r for r in record["revisions"] if any("子目标" in change for change in r["changes"])]
    later = [change for revision in planned[1:] for change in revision["changes"]]
    replanned = any(change.startswith("新增子目标") or change.endswith("→ 放弃") for change in later)
    overturned = tuple(f"→ {standing}" for standing in (Standing.WITHDRAWN, Standing.SHAKEN))
    hidden = [name for name in case.hidden_entities if name not in case.question]
    return {
        "discovered": _share(any(name.lower() in move["args"].lower() for move in moves) for name in hidden),
        "replanned": float(replanned),
        "corrected": float(any(change.endswith(overturned) for change in changes)),
        "recovered": _recovered([move["fresh"] for move in moves]),
        "repeated": sum(move["status"] == "repeated" for move in moves) / len(moves) if moves else None,
        "forced_stop": float(record["stoppedBy"] is not None),
    }


def _recovered(fresh: list[int]) -> float | None:
    """走进过死路的，之后有没有再找到新内容。没走进过就不适用。"""
    idle, stuck = 0, False
    for count in fresh:
        if count:
            if stuck:
                return 1.0
            idle = 0
        else:
            idle += 1
            stuck = stuck or idle >= _DEAD_END
    return 0.0 if stuck else None


def _recall(expected: list[str], seen: list[str]) -> float | None:
    return _share(name in seen for name in expected)


def _share(hits) -> float | None:
    results = [bool(hit) for hit in hits]
    return sum(results) / len(results) if results else None
