"""汇总成一份 Markdown 报告。"""

import statistics
from collections.abc import Sequence
from typing import Any

from ragent_agent.evaluation.metrics import LABELS
from ragent_agent.trace.explain import Layer
from ragent_agent.trace.timing import PARTS

_BY_TAG = "covered"
_LAYERS = (
    "资料：库里没有；检索：没召回或被筛掉；判断：看到了没采用；回答：引用了没说对。"
    "普通工具循环不标引用，判断和回答分不开，都算在判断里。"
)
type Rows = Sequence[dict[str, Any]]


def render_report(results: Rows, modes: Sequence[str]) -> str:
    """results 每项是 {case, tags, mode, metrics 或 error}。"""
    lines = ["# 评测结果", "", *_header(modes)]
    lines.append(_row("完成的次数", [str(len(_of(results, mode))) for mode in modes]))
    lines.append(_row("出错的次数", [str(sum(r["mode"] == mode and "error" in r for r in results)) for mode in modes]))
    for key, (label, percent) in LABELS.items():
        cells = [_per_correct(_of(results, mode)) if key == "per_correct" else _mean(_of(results, mode), key, percent)
                 for mode in modes]
        lines.append(_row(label, cells))
    for name, share in (("用时中位数（秒）", 0.5), ("最慢的 5%（秒）", 0.95)):
        lines.append(_row(name, [_quantile(_of(results, mode), "seconds", share) for mode in modes]))

    label, percent = LABELS[_BY_TAG]
    if tags := sorted({tag for r in results for tag in r["tags"]}):
        lines += ["", f"## 按类别看“{label}”", "", *_header(modes)]
        for tag in tags:
            # 出错的也算没答对，否则越容易崩的方式越占便宜
            tagged = [r for r in results if tag in r["tags"]]
            lines.append(_row(tag, [_with_errors(tagged, mode) for mode in modes]))

    if any(r.get("timing") for r in results):
        lines += ["", "## 时间花在哪（平均秒数）", "", *_header(modes)]
        for part in PARTS:
            lines.append(_row(part, [_average([r["timing"][part] for r in _of(results, mode) if r.get("timing")]) for mode in modes]))

    if any(r.get("lost") for r in results):
        lines += ["", "## 没答对的丢在哪一层", "", *_header(modes)]
        for layer in Layer:
            lines.append(_row(layer, [
                str(sum(lost["layer"] == layer for r in _of(results, mode) for lost in r.get("lost", []))) for mode in modes]))
        lines += ["", _LAYERS]

    if errors := [r for r in results if "error" in r]:
        lines += ["", "## 出错的", "", *(f"- {r['case']}（{r['mode']}）：{r['error']}" for r in errors)]
    return "\n".join([*lines, "", "“-”表示不适用或没有记录。除了按类别那张表，出错的不计入平均。", ""])


def _of(results: Rows, mode: str) -> list[dict[str, Any]]:
    return [r for r in results if r["mode"] == mode and "metrics" in r]


def _values(results: Rows, key: str) -> list[float]:
    return [value for r in results if (value := r["metrics"].get(key)) is not None]


def _mean(results: Rows, key: str, percent: bool) -> str:
    values = _values(results, key)
    return "-" if not values else f"{statistics.mean(values):.0%}" if percent else _average(values)


def _average(values: Sequence[float]) -> str:
    return f"{statistics.mean(values):,.1f}" if values else "-"


def _with_errors(results: Rows, mode: str) -> str:
    values = [r.get("metrics", {}).get(_BY_TAG, 0.0) or 0.0 for r in results if r["mode"] == mode]
    return f"{statistics.mean(values):.0%}" if values else "-"


def _per_correct(results: Rows) -> str:
    correct = sum(_values(results, _BY_TAG))
    return f"{sum(_values(results, 'tokens')) / correct:,.0f}" if correct else "-"


def _quantile(results: Rows, key: str, share: float) -> str:
    values = sorted(_values(results, key))
    return f"{values[min(int(len(values) * share), len(values) - 1)]:,.1f}" if values else "-"


def _header(modes: Sequence[str]) -> list[str]:
    return ["| | " + " | ".join(modes) + " |", "|---|" + "---|" * len(modes)]


def _row(name: str, cells: Sequence[str]) -> str:
    return f"| {name} | " + " | ".join(cells) + " |"
