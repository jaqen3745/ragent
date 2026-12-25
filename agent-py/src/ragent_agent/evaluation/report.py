"""汇总成一份 Markdown 报告。"""

from collections.abc import Sequence
from typing import Any

from ragent_agent.evaluation.metrics import LABELS
from ragent_agent.trace.explain import Layer

_BY_TAG = "covered"
_LAYERS = (
    "资料：库里没有；检索：没召回或被筛掉；判断：看到了没采用；回答：引用了没说对。"
    "普通工具循环不标引用，判断和回答分不开，都算在判断里。"
)


def render_report(results: Sequence[dict[str, Any]], modes: Sequence[str]) -> str:
    """results 每项是 {case, tags, mode, metrics 或 error}。"""
    lines = ["# 评测结果", "", "| | " + " | ".join(modes) + " |", "|---|" + "---|" * len(modes)]
    lines.append(_row("完成的次数", [str(len(_of(results, mode))) for mode in modes]))
    lines.append(_row("出错的次数", [str(sum(r["mode"] == mode and "error" in r for r in results)) for mode in modes]))
    for key, (label, percent) in LABELS.items():
        lines.append(_row(label, [_mean(_of(results, mode), key, percent) for mode in modes]))

    label, percent = LABELS[_BY_TAG]
    tags = sorted({tag for r in results for tag in r["tags"]})
    if tags:
        lines += ["", f"## 按类别看“{label}”", "", "| | " + " | ".join(modes) + " |", "|---|" + "---|" * len(modes)]
        for tag in tags:
            tagged = [r for r in results if tag in r["tags"]]
            lines.append(_row(tag, [_mean(_of(tagged, mode), _BY_TAG, percent) for mode in modes]))

    if any(r.get("lost") for r in results):
        lines += ["", "## 没答对的要点丢在哪一层", "", "| | " + " | ".join(modes) + " |", "|---|" + "---|" * len(modes)]
        for layer in Layer:
            lines.append(_row(layer, [
                str(sum(lost["layer"] == layer for r in _of(results, mode) for lost in r.get("lost", []))) for mode in modes]))
        lines += ["", _LAYERS]

    if errors := [r for r in results if "error" in r]:
        lines += ["", "## 出错的", "", *(f"- {r['case']}（{r['mode']}）：{r['error']}" for r in errors)]
    return "\n".join([*lines, "", "“-”表示不适用或没有记录。出错的不计入平均。", ""])


def _of(results: Sequence[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
    return [r for r in results if r["mode"] == mode and "metrics" in r]


def _mean(results: Sequence[dict[str, Any]], key: str, percent: bool) -> str:
    values = [value for r in results if (value := r["metrics"].get(key)) is not None]
    if not values:
        return "-"
    mean = sum(values) / len(values)
    return f"{mean:.0%}" if percent else f"{mean:,.1f}"


def _row(name: str, cells: Sequence[str]) -> str:
    return f"| {name} | " + " | ".join(cells) + " |"
