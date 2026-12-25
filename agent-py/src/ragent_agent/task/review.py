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
_LOOKUPS_MIN = 2


def review(state: TaskState, outcome: Outcome) -> list[str]:
    """返回对不上的地方，空列表表示可以收尾。"""
    by_standing = _group(state)
    solid = [i for standing in SOLID for i in by_standing.get(standing, [])]
    disputed = by_standing.get(Standing.DISPUTED, [])
    shaken = by_standing.get(Standing.SHAKEN, [])
    guesses = by_standing.get(Standing.HYPOTHESIS, [])
    open_goals = [s.id for s in state.open_subgoals()]
    missing = list(state.gaps)
    dropped = [s.id for s in state.subgoals.values() if s.status == "dropped"]
    problems = []

    if shaken and not solid:
        problems.append(f"{_ids(shaken)} 的前提已经不成立，重新查清楚，用 replaces 换掉")
    if outcome not in _NOTHING_FOUND and state.structured and not solid and not disputed:
        problems.append("没有一条站得住的结论，应该接着找，或改成 insufficient")
    match outcome:
        case Outcome.ANSWERED:
            if open_goals:
                problems.append(f"子目标 {_ids(open_goals)} 还没了结：把查到的记下来并填 closes，或用 plan_task 放弃它")
            if missing:
                problems.append(f"{_ids(missing)} 在资料里没有，算不上完整回答，应该是 partial")
            if disputed:
                problems.append(f"{_ids(disputed)} 有矛盾：查清哪个对，用 replaces 换掉错的；查不清就改成 conflicting")
        case Outcome.PARTIAL:
            if not (open_goals or missing or dropped):
                problems.append("没有记录缺了什么，用 note_finding 记一条 missing，写清楚哪部分没有答案")
        case Outcome.UNCERTAIN:
            if not (guesses or disputed or missing):
                problems.append("没有记录哪里不确定，把拿不准的记成 guess")
        case Outcome.CONFLICTING:
            if not disputed:
                problems.append("没有记录矛盾，把相反的说法都记下来，用 contradicts 标明")
        case Outcome.INSUFFICIENT | Outcome.UNANSWERABLE:
            if state.lookups() < _LOOKUPS_MIN:
                problems.append("只查过一次。没查到不等于没有，换关键词查找、看目录或直接阅读相关文档后再下结论")
            if outcome is Outcome.UNANSWERABLE and solid:
                problems.append(f"已经有站得住的结论 {_ids(solid)}，应该是 partial")
    return problems


def assess(state: TaskState) -> Outcome:
    """按状态推断完成情况。模型没有主动收尾、或被叫停时用，宁可说低不说高。"""
    searched = [move for move in state.moves if move.status == "done"]
    if not state.structured:
        empty = searched and not any(move.sources for move in searched)
        if empty:
            return Outcome.INSUFFICIENT
        # 被叫停时还没查完，不能算完整回答
        return Outcome.PARTIAL if state.stopped_by else Outcome.ANSWERED
    by_standing = _group(state)
    if by_standing.get(Standing.DISPUTED):
        return Outcome.CONFLICTING
    solid = any(by_standing.get(standing) for standing in SOLID)
    if not solid:
        unsure = by_standing.get(Standing.HYPOTHESIS) or by_standing.get(Standing.SHAKEN)
        return Outcome.UNCERTAIN if unsure else Outcome.INSUFFICIENT
    return Outcome.PARTIAL if state.open_subgoals() or state.gaps else Outcome.ANSWERED


def _group(state: TaskState) -> dict[Standing, list[str]]:
    groups: dict[Standing, list[str]] = {}
    for claim_id, standing in state.standings().items():
        groups.setdefault(standing, []).append(claim_id)
    return groups


def _ids(ids: list[str]) -> str:
    return "、".join(ids)
