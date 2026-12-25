"""从链路里自动找问题，以及定位一段原文丢在哪一步。

这里只认“环节”的进出、出错、耗时这些通用的东西，不认识具体的工具。新加的工具和环节不用改这里。
"""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from ragent_agent.trace.recorder import RunTrace

type Step = dict[str, Any]

# 收尾时的两个环节：看到的资料里，写进结论的、回答里引用的
ADOPT, CITE = "adopt", "cite"
_SLOW_MS = 30_000
_TOOL_MARK = "tool"


@dataclass(frozen=True)
class Issue:
    rule: str
    # 从外到内的步骤名
    where: str
    text: str
    span_id: str


class Tree:
    def __init__(self, spans: list[Step]):
        self.steps = spans
        self._by_id = {step["id"]: step for step in spans}
        self._children: dict[str | None, list[Step]] = defaultdict(list)
        for step in spans:
            self._children[step.get("parent")].append(step)

    @property
    def root(self) -> Step:
        return self.steps[0]

    def children(self, step: Step) -> list[Step]:
        return self._children[step["id"]]

    def ancestors(self, step: Step) -> list[Step]:
        """从自己到根。"""
        path = [step]
        while parent := self._by_id.get(path[-1].get("parent") or ""):
            path.append(parent)
        return path

    def where(self, step: Step) -> str:
        return " > ".join(label(s) for s in reversed(self.ancestors(step)[:-1])) or label(step)

    def tool_of(self, step: Step) -> Step | None:
        return next((s for s in self.ancestors(step) if s.get(_TOOL_MARK)), None)


def label(step: Step) -> str:
    return step.get("tool") or step["name"]


# ---------------------------------------------------------------- 自动检查
type Rule = Callable[[Tree], Iterable[tuple[Step, str]]]


def _failed(tree: Tree) -> Iterable[tuple[Step, str]]:
    """只报最里面的那一步，外层是跟着失败的。"""
    for step in tree.steps:
        if step.get("error") and not any(child.get("error") for child in tree.children(step)):
            yield step, step["error"]


def _degraded(tree: Tree) -> Iterable[tuple[Step, str]]:
    return ((step, step["warning"]) for step in tree.steps if step.get("warning"))


def _emptied(tree: Tree) -> Iterable[tuple[Step, str]]:
    for step in tree.steps:
        if step.get("in") and step.get("out") == []:
            yield step, f"进来 {len(step['in'])} 条，一条都没留下"


def _found_nothing(tree: Tree) -> Iterable[tuple[Step, str]]:
    return ((step, "什么都没找到") for step in tree.steps if "in" not in step and step.get("out") == []
            and not any("out" in child for child in tree.children(step)))


def _slow(tree: Tree) -> Iterable[tuple[Step, str]]:
    for step in tree.steps[1:]:
        if step["ms"] >= _SLOW_MS and not any(child["ms"] >= _SLOW_MS for child in tree.children(step)):
            yield step, f"用了 {step['ms'] / 1000:.0f} 秒"


def _no_tools(tree: Tree) -> Iterable[tuple[Step, str]]:
    if not any(step.get(_TOOL_MARK) for step in tree.steps):
        yield tree.root, "没有调用任何工具就回答了，内容只能来自模型自己或前面的对话"


def _marked(tree: Tree) -> Iterable[tuple[Step, str]]:
    """运行自己在根节点上留的话，比如被叫停、去掉了假引用。"""
    return ((tree.root, text) for text in (tree.root.get("extra") or {}).get("notes") or [])


RULES: dict[str, Rule] = {
    "出错": _failed, "降级": _degraded, "全部筛掉": _emptied, "没找到": _found_nothing, "太慢": _slow,
    "没查就答": _no_tools, "运行提示": _marked,
}


def find_issues(trace: RunTrace) -> list[Issue]:
    tree = Tree(trace.spans)
    return [Issue(name, tree.where(step), text, step["id"]) for name, rule in RULES.items() for step, text in rule(tree)]


# ---------------------------------------------------------------- 定位
@dataclass(frozen=True)
class Attempt:
    """这段原文在一次查找（或最后的采用、引用）里走到了哪里。"""

    step: Step
    where: str
    # 经过并且留下来了的环节
    passed: tuple[str, ...]
    # 在哪个环节不见的。走到底了为 None，一开始就没有时是源头那一步
    lost: Step | None
    score: float | None


def follow(trace: RunTrace, item_ids: set[str]) -> list[Attempt]:
    """沿着环节走一遍。同一个最外层环节里的算一次。"""
    tree = Tree(trace.spans)
    groups: dict[str, list[Step]] = defaultdict(list)
    for step in tree.steps:
        if "out" in step:
            outermost = [s for s in tree.ancestors(step) if "out" in s][-1]
            groups[outermost["id"]].append(step)
    return [_attempt(tree, sorted(steps, key=lambda s: s["ended"]), item_ids) for steps in groups.values()]


def _attempt(tree: Tree, steps: list[Step], ids: set[str]) -> Attempt:
    outermost = min(steps, key=lambda s: len(tree.ancestors(s)))
    holds = [step for step in steps if _score_in(step["out"], ids) is not None]
    passed = tuple(label(step) for step in holds)
    score = _score_in(holds[-1]["out"], ids)[0] if holds else None
    if holds and holds[-1] is steps[-1]:
        lost = None
    elif holds:
        after = steps[next(i for i, step in enumerate(steps) if step is holds[-1]) + 1:]
        # 并行的几路里，接着它往下走的是进来的东西里有它的那一步
        lost = next((step for step in after if _score_in(step.get("in"), ids) is not None), after[0])
    else:
        lost = next((step for step in steps if _score_in(step.get("in"), ids) is not None), steps[0])
    return Attempt(outermost, tree.where(outermost), passed, lost, score)


def _score_in(items: list | None, ids: set[str]) -> tuple[float | None] | None:
    """在不在里面。在的话返回 (分数,)，分数本身可能是空的。"""
    return next(((item[1],) for item in items or [] if item[0] in ids), None)
