"""收尾前的检查：说的完成情况，和工作记忆里实际有的对不对得上。

只看状态，不调模型。模型说“都解决了”但还有没了结的子目标、没消解的矛盾，就退回去。
"""

from ragent_agent.task.state import SOLID, Outcome, Standing, TaskState

MEANING = {
    Outcome.ANSWERED: "完整回答",
    Outcome.PARTIAL: "部分回答",
    Outcome.UNCERTAIN: "回答存在不确定",
    Outcome.CONFLICTING: "资料互相矛盾",
    Outcome.INSUFFICIENT: "依据不足",
    Outcome.UNANSWERABLE: "知识库无法回答",
}
_NOTHING_FOUND = (Outcome.INSUFFICIENT, Outcome.UNANSWERABLE)
_WAYS_MIN = 2


def review(state: TaskState, outcome: Outcome) -> list[str]:
    """返回对不上的地方，空列表表示可以收尾。"""
    by_standing = _group(state)
    solid = [i for standing in SOLID for i in by_standing.get(standing, [])]
    disputed = by_standing.get(Standing.DISPUTED, [])
    shaken = by_standing.get(Standing.SHAKEN, [])
    guesses = by_standing.get(Standing.HYPOTHESIS, [])
    open_goals = [s.id for s in state.open_subgoals()]
    open_gaps = [g.id for g in state.gaps.values() if g.status == "open"]
    missing = [g.id for g in state.gaps.values() if g.status == "unavailable"]
    dropped = [s.id for s in state.subgoals.values() if s.status == "dropped"]
    problems = []

    if shaken:
        problems.append(f"{_ids(shaken)} 的前提已经不成立，重新找依据、改写或撤回")
    if outcome not in _NOTHING_FOUND and state.structured and not solid and not disputed:
        problems.append("没有一条站得住的结论，应该接着找，或改成 insufficient")
    match outcome:
        case Outcome.ANSWERED:
            if open_goals:
                problems.append(f"子目标 {_ids(open_goals)} 还没了结：完成它，或说明为什么不用做了")
            if open_gaps:
                problems.append(f"缺口 {_ids(open_gaps)} 还没有结果：接着找，确实没有就标成 unavailable")
            if missing:
                problems.append(f"{_ids(missing)} 在资料里没有，算不上完整回答，应该是 partial")
            if disputed:
                problems.append(f"{_ids(disputed)} 有矛盾：查清哪个对，查不清就改成 conflicting")
            if guesses:
                problems.append(f"{_ids(guesses)} 还没有依据：去验证或撤回，验证不了就改成 uncertain")
        case Outcome.PARTIAL:
            if not (open_goals or open_gaps or missing or dropped):
                problems.append("没有记录缺了什么，用 gaps 写清楚哪部分没有答案")
        case Outcome.UNCERTAIN:
            if not (guesses or disputed or open_gaps or missing):
                problems.append("没有记录哪里不确定，把拿不准的写成结论或缺口")
        case Outcome.CONFLICTING:
            if not disputed:
                problems.append("没有记录矛盾，把相反的说法用 against 或 conflicts_with 记下来")
        case Outcome.INSUFFICIENT | Outcome.UNANSWERABLE:
            if len(state.ways_tried()) < _WAYS_MIN:
                problems.append("只试过一种找法。没查到不等于没有，换关键词查找、看目录或直接阅读相关文档后再下结论")
            if outcome is Outcome.UNANSWERABLE and solid:
                problems.append(f"已经有站得住的结论 {_ids(solid)}，应该是 partial")
    return problems


def assess(state: TaskState) -> Outcome:
    """按状态推断完成情况。模型没有主动收尾、或被叫停时用，宁可说低不说高。"""
    searched = [move for move in state.moves if move.status == "done"]
    if not state.structured:
        empty = searched and not any(move.sources for move in searched)
        return Outcome.INSUFFICIENT if empty else Outcome.ANSWERED
    by_standing = _group(state)
    if by_standing.get(Standing.DISPUTED):
        return Outcome.CONFLICTING
    solid = any(by_standing.get(standing) for standing in SOLID)
    unsure = by_standing.get(Standing.HYPOTHESIS) or by_standing.get(Standing.SHAKEN)
    if not solid:
        return Outcome.UNCERTAIN if unsure else Outcome.INSUFFICIENT
    if state.open_subgoals() or any(gap.status != "filled" for gap in state.gaps.values()):
        return Outcome.PARTIAL
    return Outcome.UNCERTAIN if unsure else Outcome.ANSWERED


def _group(state: TaskState) -> dict[Standing, list[str]]:
    groups: dict[Standing, list[str]] = {}
    for claim_id, standing in state.standings().items():
        groups.setdefault(standing, []).append(claim_id)
    return groups


def _ids(ids: list[str]) -> str:
    return "、".join(ids)
