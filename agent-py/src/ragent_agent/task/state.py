"""工作记忆：目标、计划、结论和行动记录。

目标由系统写入，模型改不了。计划和发现由模型提交，代码校验过才生效，一条不对只退那一条。
结论成不成立不由模型说了算，而是从依据算出来的：换掉一条，靠它推出来的结论会跟着动摇。
"""

import re
from collections.abc import Sequence
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ragent_agent.task.ledger import Ledger

_TEXT_MAX = 500
_ITEMS_MAX = 60
_SAID_MAX = 3


class Standing(StrEnum):
    """一条结论现在站不站得住。"""

    CONFIRMED = "有依据"
    INFERRED = "推断"
    HYPOTHESIS = "待验证"
    DISPUTED = "有矛盾"
    SHAKEN = "前提已动摇"
    WITHDRAWN = "已撤回"


SOLID = frozenset({Standing.CONFIRMED, Standing.INFERRED})
FALLEN = frozenset({Standing.WITHDRAWN, Standing.SHAKEN})


class Outcome(StrEnum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    UNCERTAIN = "uncertain"
    CONFLICTING = "conflicting"
    INSUFFICIENT = "insufficient"
    UNANSWERABLE = "unanswerable"


class Resume(StrEnum):
    """接着做哪一个。"""

    LAST = "last"
    UNFINISHED = "unfinished"


STATUS = {"open": "进行中", "done": "完成", "dropped": "放弃"}


# ---------------------------------------------------------------- 状态
class Quote(BaseModel):
    source: str
    quote: str


class Subgoal(BaseModel):
    id: str
    text: str
    status: Literal["open", "done", "dropped"] = "open"
    note: str = ""


class Claim(BaseModel):
    id: str
    text: str
    # 回答的是哪个子目标
    subgoal: str | None = None
    support: list[Quote] = []
    # 由哪些结论推出来的
    based_on: list[str] = []
    conflicts_with: list[str] = []
    # 被哪条换掉了。换掉之后不再成立
    replaced_by: str | None = None
    # 收尾前另外请模型核对依据撑不撑得起。没核对过的先算数，partly 是只撑得起一部分
    verdict: Literal["unchecked", "yes", "partly", "no"] = "unchecked"


class Gap(BaseModel):
    """找过了，资料里没有。"""

    id: str
    text: str


class Move(BaseModel):
    """一次行动，由系统记录。"""

    step: int
    tool: str
    # 用的哪种找法
    way: str
    args: str
    signature: str
    sources: list[str] = []
    fresh: int = 0
    status: Literal["running", "done", "failed", "repeated"] = "running"


class Revision(BaseModel):
    """一次认知变化。变化是系统比较前后状态得出的，不是模型自己说的。"""

    step: int
    thought: str
    changes: list[str]


# ---------------------------------------------------------------- 修改
class _Patch(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True, str_max_length=_TEXT_MAX)


class SubgoalPatch(_Patch):
    # 不给编号就是新的
    id: str | None = Field(default=None, pattern=r"^S\d{1,3}$")
    text: str | None = None
    status: Literal["open", "done", "dropped"] | None = None
    note: str | None = None


class Plan(_Patch):
    subgoals: list[SubgoalPatch] = []
    thought: str = ""
    constraints: list[str] = []
    lifted: list[str] = []
    resume: Resume | None = None


class Finding(_Patch):
    kind: Literal["fact", "inference", "guess", "missing"]
    text: str = Field(min_length=1)
    quotes: list[Quote] = []
    based_on: list[str] = []
    # 弄清了哪个子目标
    closes: str | None = None
    # 换掉之前哪一条
    replaces: str | None = None
    contradicts: str | None = None


class ChangeRejected(Exception):
    pass


class TaskState(BaseModel):
    goal: str
    # 接着做之前的任务时，用户后来说的话
    followups: list[str] = []
    subgoals: dict[str, Subgoal] = {}
    claims: dict[str, Claim] = {}
    gaps: dict[str, Gap] = {}
    moves: list[Move] = []
    revisions: list[Revision] = []
    # 走到第几步。用户确认写操作后接着数
    steps: int = 0
    # 最近一次有进展、最近一次整理认知，各是第几步
    progressed_at: int = 0
    noted_at: int = 0
    outcome: Outcome | None = None
    unresolved: str = ""
    # 被执行保护叫停的原因
    stopped_by: str | None = None
    # 回答里引用过的来源
    cited: list[str] = []

    # ---------------------------------------------------------------- 判断
    @property
    def structured(self) -> bool:
        """有没有计划、结论或缺口。简单问题直接回答，这些都是空的。"""
        return bool(self.subgoals or self.claims or self.gaps)

    @property
    def finished(self) -> bool:
        return self.outcome in (Outcome.ANSWERED, Outcome.UNANSWERABLE) and not self.stopped_by

    def standing(self, claim_id: str) -> Standing:
        claim = self.claims[claim_id]
        if claim.replaced_by:
            return Standing.WITHDRAWN
        premises = [self.standing(premise) for premise in claim.based_on]
        if not claim.support and any(premise in FALLEN for premise in premises):
            return Standing.SHAKEN
        if self._rivals(claim):
            return Standing.DISPUTED
        if claim.verdict == "no":
            return Standing.HYPOTHESIS
        if claim.support:
            return Standing.CONFIRMED
        if premises and all(premise in SOLID for premise in premises):
            return Standing.INFERRED
        return Standing.HYPOTHESIS

    def standings(self) -> dict[str, Standing]:
        return {claim_id: self.standing(claim_id) for claim_id in self.claims}

    def _rivals(self, claim: Claim) -> list[str]:
        """和它矛盾、而且还没被换掉的结论。矛盾是相互的，登记在哪一边都算。"""
        return [
            other.id for other in self.claims.values()
            if other.id != claim.id and not other.replaced_by
            and (other.id in claim.conflicts_with or claim.id in other.conflicts_with)
        ]

    def open_subgoals(self) -> list[Subgoal]:
        return [subgoal for subgoal in self.subgoals.values() if subgoal.status == "open"]

    def used_sources(self) -> set[str]:
        return {quote.source for claim in self.claims.values() for quote in claim.support}

    def lookups(self) -> int:
        """一共做过几次不一样的查找。"""
        return len({(move.way, move.args) for move in self.moves if move.status == "done"})

    # ---------------------------------------------------------------- 修改
    def plan(self, plan: Plan, step: int) -> tuple["TaskState", list[str]]:
        """返回 (新状态, 发生了哪些变化)。不改自己，校验不过时抛 ChangeRejected。"""
        draft = self._draft()
        for patch in plan.subgoals:
            same = next((s.id for s in draft.subgoals.values() if s.text == patch.text), None)
            key = patch.id or same or _next_id("S", draft.subgoals)
            given = patch.model_dump(exclude_none=True, exclude={"id"})
            if key in draft.subgoals:
                draft.subgoals[key] = draft.subgoals[key].model_copy(update=given)
            elif "text" in given:
                draft.subgoals[key] = Subgoal(id=key, **given)
            else:
                raise ChangeRejected(f"没有 {key} 这个子目标，新加的要写 text")
        if len(draft.subgoals) > _ITEMS_MAX:
            raise ChangeRejected(f"子目标超过 {_ITEMS_MAX} 条，合并后再记")
        return self._changed_to(draft, step, plan.thought)

    def note(self, finding: Finding, ledger: Ledger, step: int) -> tuple["TaskState", list[str]]:
        """记一条发现，编号由系统给。返回值和 plan 一样。"""
        draft = self._draft()
        draft._check(finding, ledger)
        if finding.kind == "missing":
            new = _next_id("G", draft.gaps)
            draft.gaps[new] = Gap(id=new, text=finding.text)
        else:
            quotes = finding.quotes if finding.kind == "fact" else []
            premises = finding.based_on
            if finding.kind == "inference" and not premises:
                premises = [i for i, standing in draft.standings().items() if standing in SOLID]
            same = next((c for c in draft.claims.values() if c.text == finding.text and not c.replaced_by), None)
            new = same.id if same else _next_id("C", draft.claims)
            claim = draft.claims.setdefault(new, Claim(id=new, text=finding.text))
            claim.support += [q for q in quotes if q not in claim.support]
            claim.based_on = list(dict.fromkeys([*claim.based_on, *(i for i in premises if i != new)]))
            claim.verdict = "unchecked"
            claim.subgoal = finding.closes or claim.subgoal
            if finding.contradicts and finding.contradicts != new:
                claim.conflicts_with = list(dict.fromkeys([*claim.conflicts_with, finding.contradicts]))
        if finding.replaces and finding.replaces != new:
            if finding.replaces in draft.gaps:
                del draft.gaps[finding.replaces]
            else:
                draft.claims[finding.replaces].replaced_by = new
        if finding.closes:
            status = "dropped" if finding.kind == "missing" else "done"
            draft.subgoals[finding.closes] = draft.subgoals[finding.closes].model_copy(
                update={"status": status, "note": f"见 {new}"})
        return self._changed_to(draft, step, "")

    def _check(self, finding: Finding, ledger: Ledger) -> None:
        if finding.kind == "fact":
            if not finding.quotes:
                raise ChangeRejected("原文写明的要给 quotes；没有原话的，用 inference 或 guess")
            if problem := next(filter(None, (ledger.check_quote(q.source, q.quote) for q in finding.quotes)), None):
                raise ChangeRejected(problem)
        if finding.kind == "inference" and not finding.based_on and not SOLID & set(self.standings().values()):
            raise ChangeRejected("还没有站得住的结论可以往下推。先记 fact，没有依据的用 guess")
        for given in (*finding.based_on, finding.contradicts):
            if given and given not in self.claims:
                raise ChangeRejected(f"没有 {given} 这条结论，现有：{'、'.join(self.claims) or '无'}")
        if finding.replaces and finding.replaces not in self.claims and finding.replaces not in self.gaps:
            raise ChangeRejected(f"没有 {finding.replaces} 这一条可以换掉，现有：{'、'.join([*self.claims, *self.gaps]) or '无'}")
        if finding.closes and finding.closes not in self.subgoals:
            raise ChangeRejected(f"没有 {finding.closes} 这个子目标，现有：{'、'.join(self.subgoals) or '无'}")
        if len(self.claims) >= _ITEMS_MAX:
            raise ChangeRejected(f"结论已经有 {_ITEMS_MAX} 条，够多了，先收尾")

    def _draft(self) -> "TaskState":
        draft = self.model_copy(deep=True)
        # 行动由系统记录，沿用同一份：同一批里还在执行的工具要往里面填结果
        draft.moves = self.moves
        return draft

    def _changed_to(self, draft: "TaskState", step: int, thought: str) -> tuple["TaskState", list[str]]:
        changes = compare(self, draft)
        if changes:
            draft.progressed_at = step
            # 说过可以收尾之后又有变化，之前的判断作废
            draft.outcome = None
        draft.noted_at = step
        draft.revisions.append(Revision(step=step, thought=thought, changes=changes))
        return draft, changes


# 只有这几个字的，不用模型判断
_GO_ON = re.compile(r"(请|麻烦)?(你)?(继续|接着)(做|说|查|来|吧|呀|啊|处理|回答|刚才的|上面的)*[。.!！~]*")


class Workspace(BaseModel):
    """一个会话的工作台，和上下文一起存。"""

    ledger: Ledger = Field(default_factory=Ledger)
    # 用户提的限制条件，换了问题也还算数，直到用户改口
    constraints: list[str] = []
    task: TaskState | None = None
    # 用户前面几句话，从早到晚。这句话可能是在回答反问或补充
    said: list[str] = []
    # 上一个问题
    previous: TaskState | None = None
    # 列过计划、没做完的任务。中间插几句别的，不影响之后再接着做
    unfinished: TaskState | None = None

    def begin(self, text: str) -> TaskState:
        """用户说了一句话。先当成新的目标，是不是接着上一个由模型判断。"""
        last = self.task
        if last is not None:
            # 后来做完的任务不能把更早没做完的挤掉
            if last.structured and not last.finished:
                self.unfinished = last
            elif last.finished and self.unfinished and self.unfinished.goal == last.goal:
                # 存盘再读出来，同一个任务会变成两份。做完了的那份不能还挂着
                self.unfinished = None
            self.previous = last
            self.said = [*self.said, last.followups[-1] if last.followups else last.goal][-_SAID_MAX:]
        kept = [task for task in (self.previous, self.unfinished) if task]
        self.ledger.forget_texts({source for task in kept for source in (*task.used_sources(), *task.cited)})
        self.task = TaskState(goal=text)
        if _GO_ON.fullmatch(text.strip()) and last is not None:
            if self.unfinished is None:
                self.resume(Resume.LAST)
            elif self.unfinished is last or not last.moves:
                self.resume(Resume.UNFINISHED)
            # 有没做完的任务、中间又问过一个查了资料的问题时，说的是哪个拿不准，交给模型判断
        return self.task

    def resume(self, which: Resume) -> bool:
        """接着做之前的任务：目标还是原来的，用户这句话算补充。没有那个任务时返回 False。"""
        resumed = self.unfinished if which is Resume.UNFINISHED else self.previous
        if resumed is None or self.task is None:
            return False
        current, offset = self.task, resumed.steps
        for move in current.moves:
            move.step += offset
        resumed.moves += current.moves
        resumed.followups += [current.goal, *current.followups]
        resumed.steps = offset + current.steps
        resumed.progressed_at = resumed.noted_at = resumed.steps
        resumed.outcome, resumed.stopped_by, resumed.unresolved = None, None, ""
        self.task = resumed
        # 两个都指着它时一起清掉，免得同一个任务出现两次
        self.previous = None if self.previous is resumed else self.previous
        self.unfinished = None if self.unfinished is resumed else self.unfinished
        return True

    def limit(self, added: Sequence[str], lifted: Sequence[str]) -> list[str]:
        """改用户的限制条件，返回变化。"""
        gone = [c for c in self.constraints if c in lifted]
        new = [c for c in dict.fromkeys(added) if c and c not in self.constraints]
        self.constraints = [c for c in self.constraints if c not in gone] + new
        return [f"新增约束：{c}" for c in new] + [f"取消约束：{c}" for c in gone]


def compare(before: TaskState, after: TaskState) -> list[str]:
    """只报实质变化。只改措辞不算进展，否则反复改笔记也能躲过停滞检查。"""
    changes = []
    for item in after.subgoals.values():
        old = before.subgoals.get(item.id)
        if old is None:
            changes.append(f"新增子目标 {item.id}：{item.text}")
        elif old.status != item.status:
            changes.append(f"子目标 {item.id}：{STATUS[old.status]} → {STATUS[item.status]}")
    changes += [f"新增缺口 {gap.id}：{gap.text}" for gap in after.gaps.values() if gap.id not in before.gaps]
    changes += [f"去掉缺口 {gap.id}：{gap.text}" for gap in before.gaps.values() if gap.id not in after.gaps]
    was, now = before.standings(), after.standings()
    for claim_id, standing in now.items():
        if claim_id not in was:
            changes.append(f"新增结论 {claim_id}（{standing}）：{after.claims[claim_id].text}")
        elif was[claim_id] != standing:
            changes.append(f"结论 {claim_id}：{was[claim_id]} → {standing}")
    return changes


def _next_id(letter: str, items: dict[str, Any]) -> str:
    return f"{letter}{max((int(key[1:]) for key in items), default=0) + 1}"
