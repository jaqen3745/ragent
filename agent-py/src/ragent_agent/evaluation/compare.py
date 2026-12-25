"""两次评测比一比：同一道题成对地看，数有多少从错变对、多少从对变错。

    python -m ragent_agent.evaluation.compare 旧结果目录... --with 新结果目录...

先拿同一个版本的两次结果比一遍，知道自然波动有多大。变化没有超过它，不算变好。
"""

import argparse
import json
import statistics
from collections import defaultdict
from collections.abc import Sequence
from math import comb
from pathlib import Path
from typing import Any

type Rows = list[dict[str, Any]]


def load(folders: Sequence[Path]) -> Rows:
    return [json.loads(line) | {"set": folder.name.split("@")[0]} for folder in folders
            for line in (folder / "results.jsonl").read_text(encoding="utf-8").splitlines()]


def compare(old: Rows, new: Rows) -> str:
    """目录名里 @ 前面的部分相同，才算同一套资料。"""
    lines = ["| 方式 | 题 | 旧答对率 | 新答对率 | 错变对 | 对变错 | 碰巧的可能 | token 变化 | 用时变化 |", "|" + "---|" * 9]
    before, after = _group(old), _group(new)
    for mode in sorted({key[-1] for key in before.keys() & after.keys()}):
        keys = sorted((key for key in before.keys() & after.keys() if key[-1] == mode), key=str)
        pairs = [(before[key], after[key]) for key in keys]
        scores = [(_score(a), _score(b)) for a, b in pairs]
        better, worse = sum(b > a for a, b in scores), sum(b < a for a, b in scores)
        lines.append(
            f"| {mode} | {len(pairs)} | {statistics.mean(a for a, _ in scores):.0%} | {statistics.mean(b for _, b in scores):.0%}"
            f" | {better} | {worse} | {chance(better, worse):.0%} | {_change(pairs, 'tokens')} | {_change(pairs, 'seconds')} |")
    return "\n".join([*lines, "", "“碰巧的可能”低于 5% 才当真。用时和 token 是逐题比值的中位数。"])


def chance(better: int, worse: int) -> float:
    """要是两边其实一样，差距至少这么大的概率（符号检验，双侧）。"""
    n, most = better + worse, max(better, worse)
    return min(2 * sum(comb(n, k) for k in range(most, n + 1)) / 2**n, 1.0) if n else 1.0


def _group(rows: Rows) -> dict[tuple, Rows]:
    groups: dict[tuple, Rows] = defaultdict(list)
    for row in rows:
        groups[row["set"], row["case"], row.get("fault") or "", row["mode"]].append(row)
    return groups


def _score(rows: Rows) -> float:
    """出错的算没答对。"""
    return statistics.mean(row.get("metrics", {}).get("covered") or 0.0 for row in rows)


def _change(pairs: list[tuple[Rows, Rows]], key: str) -> str:
    def typical(rows: Rows) -> float | None:
        values = [row["metrics"][key] for row in rows if "metrics" in row and row["metrics"].get(key)]
        return statistics.mean(values) if values else None

    ratios = [b / a for old, new in pairs if (a := typical(old)) and (b := typical(new))]
    return f"{statistics.median(ratios) - 1:+.0%}" if ratios else "-"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="成对比较两次评测")
    parser.add_argument("old", type=Path, nargs="+")
    parser.add_argument("--with", dest="new", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    print(compare(load(args.old), load(args.new)))
