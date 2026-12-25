"""把工作记忆写成给模型看的文字。每次请求模型前现写一份放在最后，不进会话历史。

上下文再长、旧的检索结果被清掉，目标、约束、结论和依据的编号都还在眼前。
"""

from ragent_agent.clock import now_local
from ragent_agent.task.run import TaskRun
from ragent_agent.task.state import FALLEN, STATUS, Claim, Move, Standing, TaskState

_RECENT_MOVES = 8
_FALLEN_TEXT_MAX = 60
_WAY_NAMES = {
    "search_knowledge:meaning": "按意思检索", "search_knowledge:words": "按词检索", "search_knowledge:both": "检索",
    "read_knowledge": "阅读", "browse_knowledge": "看目录", "related_knowledge": "找关联",
}
_MOVE_STATUS = {"running": "执行中", "failed": "失败", "repeated": "重复，没有执行"}


def render_task(run: TaskRun) -> str:
    state = run.state
    lines = ["<task_state>", "（系统维护的任务进展，不是用户说的话，也不要转述给用户。）", f"今天是 {now_local():%Y-%m-%d}", f"目标（用户原话）：{state.goal}"]
    lines += [f"用户后来说：{text}" for text in state.followups]
    if state.understanding:
        lines.append(f"目前的理解：{state.understanding}")
    lines += _section("约束", state.constraints)
    lines += _section("子目标", [_subgoal(state, subgoal.id) for subgoal in state.subgoals.values()])
    lines += _section("结论", [_claim(claim, state.standing(claim.id)) for claim in state.claims.values()])
    lines += _section("缺口", [
        f"{gap.id} [{STATUS[gap.status]}] {gap.text}" + (f"（{gap.note}）" if gap.note else "")
        for gap in state.gaps.values()
    ])
    lines += _section(f"最近的行动，共 {len(state.moves)} 次", [_move(move) for move in state.moves[-_RECENT_MOVES:]])
    if previous := run.workspace.previous:
        lines.append(f"上一个任务没有做完：{previous.goal}\n用户如果是要接着做它，先调用 update_task 并设 resume 为 true；"
                     "如果是新问题，不用管它")
    lines += _section("提醒", run.reminders())
    lines.append(f"还可以走 {run.steps_left} 步")
    return "\n".join([*lines, "</task_state>"])


def _section(title: str, items: list[str]) -> list[str]:
    return [f"{title}：", *(f"- {item}" for item in items)] if items else []


def _subgoal(state: TaskState, subgoal_id: str) -> str:
    subgoal = state.subgoals[subgoal_id]
    status = STATUS[subgoal.status]
    if subgoal.status == "open" and (waiting := state.waiting_for(subgoal)):
        status += f"，要等 {'、'.join(waiting)}"
    return f"{subgoal.id} [{status}] {subgoal.text}" + (f"（{subgoal.note}）" if subgoal.note else "")


def _claim(claim: Claim, standing: Standing) -> str:
    if standing in FALLEN and standing is not Standing.SHAKEN:
        # 已经不成立的只提一下，免得又绕回去
        return f"{claim.id} [{standing}] {claim.text[:_FALLEN_TEXT_MAX]}"
    details = []
    for name, quotes in (("依据", claim.support), ("反面依据", claim.against)):
        if counted := list(dict.fromkeys(quote.source for quote in quotes if quote.counts)):
            details.append(f"{name} {'、'.join(counted)}")
    if claim.based_on:
        details.append(f"由 {'、'.join(claim.based_on)} 推出")
    if claim.conflicts_with:
        details.append(f"和 {'、'.join(claim.conflicts_with)} 矛盾")
    if claim.note:
        details.append(claim.note)
    return f"{claim.id} [{standing}] {claim.text}" + (f"（{'；'.join(details)}）" if details else "")


def _move(move: Move) -> str:
    text = f"第 {move.step} 步 {_WAY_NAMES.get(move.way, move.way)} {move.args}"
    if move.status != "done":
        return f"{text} → {_MOVE_STATUS[move.status]}"
    if not move.sources:
        return f"{text} → " + ("已看过" if move.fresh else "没有找到")
    shown = "、".join(move.sources[:12]) + ("…" if len(move.sources) > 12 else "")
    return f"{text} → {shown}，新增 {move.fresh}"
