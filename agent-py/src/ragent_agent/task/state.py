"""工作记忆：目标、计划、结论、缺口和行动记录。

目标由系统写入，模型改不了。其余由模型提交修改，代码校验后整批生效，有一处不对就整批不改。
结论成不成立不由模型说了算，而是从证据算出来的：撤掉一条依据，靠它推出来的结论会跟着动摇。
"""

from collections.abc import Sequence
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ragent_agent.task.ledger import Ledger

_TEXT_MAX = 500
_ITEMS_MAX = 60


class Standing(StrEnum):
    """一条结论现在站不站得住。"""

    CONFIRMED = "有依据"
    INFERRED = "推断"
    HYPOTHESIS = "待验证"
    DISPUTED = "有矛盾"
    SHAKEN = "前提已动摇"
    REFUTED = "已否定"
    WITHDRAWN = "已撤回"


SOLID = frozenset({Standing.CONFIRMED, Standing.INFERRED})
FALLEN = frozenset({Standing.REFUTED, Standing.WITHDRAWN, Standing.SHAKEN})


class Outcome(StrEnum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    UNCERTAIN = "uncertain"
    CONFLICTING = "conflicting"
    INSUFFICIENT = "insufficient"
    UNANSWERABLE = "unanswerable"


STATUS = {
    "open": "进行中", "done": "完成", "dropped": "放弃", "filled": "已补上", "unavailable": "资料里没有",
}


# ---------------------------------------------------------------- 状态
class Quote(BaseModel):
    source: str
    quote: str
    # 收尾前会另外请模型核对原话撑不撑得起结论。没核对过的先算数
    verdict: Literal["unchecked", "holds", "fails"] = "unchecked"

    @property
    def counts(self) -> bool:
        return self.verdict != "fails"


class Subgoal(BaseModel):
    id: str
    text: str
    status: Literal["open", "done", "dropped"] = "open"
    after: list[str] = []
    note: str = ""


class Claim(BaseModel):
    id: str
    text: str
    subgoal: str | None = None
    support: list[Quote] = []
    against: list[Quote] = []
    # 由哪些结论推出来的
    based_on: list[str] = []
    conflicts_with: list[str] = []
    withdrawn: bool = False
    note: str = ""

    @property
    def supported(self) -> bool:
        return any(quote.counts for quote in self.support)

    @property
    def opposed(self) -> bool:
        return any(quote.counts for quote in self.against)


class Gap(BaseModel):
    id: str
    text: str
    status: Literal["open", "filled", "unavailable"] = "open"
    note: str = ""


class Move(BaseModel):
    """一次行动，由系统记录。"""

    step: int
    tool: str
    # 用的哪种找法，判断有没有换过方向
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
    id: str = Field(pattern=r"^S\d{1,3}$")
    text: str | None = None
    status: Literal["open", "done", "dropped"] | None = None
    after: list[str] | None = None
    note: str | None = None


class QuotePatch(_Patch):
    source: str
    quote: str


class ClaimPatch(_Patch):
    id: str = Field(pattern=r"^C\d{1,3}$")
    text: str | None = None
    subgoal: str | None = None
    support: list[QuotePatch] = []
    against: list[QuotePatch] = []
    drop_sources: list[str] = []
    based_on: list[str] | None = None
    conflicts_with: list[str] | None = None
    withdrawn: bool | None = None
    note: str | None = None


class GapPatch(_Patch):
    id: str = Field(pattern=r"^G\d{1,3}$")
    text: str | None = None
    status: Literal["open", "filled", "unavailable"] | None = None
    note: str | None = None


class StateChange(_Patch):
    thought: str = ""
    understanding: str | None = None
    constraints: list[str] = []
    subgoals: list[SubgoalPatch] = []
    claims: list[ClaimPatch] = []
    gaps: list[GapPatch] = []
    resume: bool = False


class ChangeRejected(Exception):
    def __init__(self, errors: Sequence[str]):
        super().__init__("；".join(errors))
        self.errors = list(errors)


class TaskState(BaseModel):
    goal: str
    # 接着做上一个没做完的任务时，用户后来说的话
    followups: list[str] = []
    understanding: str = ""
    # 只能加不能删，免得探索久了把用户的限制丢掉
    constraints: list[str] = []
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

    # ---------------------------------------------------------------- 判断
    @property
    def structured(self) -> bool:
        """有没有计划、结论或缺口。简单问题直接回答，这些都是空的。"""
        return bool(self.subgoals or self.claims or self.gaps)

    def standing(self, claim_id: str) -> Standing:
        claim = self.claims[claim_id]
        if claim.withdrawn:
            return Standing.WITHDRAWN
        if claim.opposed and not claim.supported:
            return Standing.REFUTED
        premises = [self.standing(premise) for premise in claim.based_on]
        if not claim.supported and any(premise in FALLEN for premise in premises):
            return Standing.SHAKEN
        if claim.opposed or self._rivals(claim):
            return Standing.DISPUTED
        if claim.supported:
            return Standing.CONFIRMED
        if premises and all(premise in SOLID for premise in premises):
            return Standing.INFERRED
        return Standing.HYPOTHESIS

    def standings(self) -> dict[str, Standing]:
        return {claim_id: self.standing(claim_id) for claim_id in self.claims}

    def _rivals(self, claim: Claim) -> list[str]:
        """和它矛盾、而且还没被否定的结论。矛盾是相互的，登记在哪一边都算。"""
        return [
            other.id for other in self.claims.values()
            if other.id != claim.id and (other.id in claim.conflicts_with or claim.id in other.conflicts_with)
            and not other.withdrawn and not (other.opposed and not other.supported)
        ]

    def open_subgoals(self) -> list[Subgoal]:
        return [subgoal for subgoal in self.subgoals.values() if subgoal.status == "open"]

    def waiting_for(self, subgoal: Subgoal) -> list[str]:
        """还没了结的前置子目标。"""
        return [i for i in subgoal.after if self.subgoals[i].status == "open"]

    def used_sources(self) -> set[str]:
        return {quote.source for claim in self.claims.values() for quote in (*claim.support, *claim.against)}

    def lookups(self) -> int:
        """一共做过几次不一样的查找。"""
        return len({(move.way, move.args) for move in self.moves if move.status == "done"})

    # ---------------------------------------------------------------- 修改
    def apply(self, change: StateChange, ledger: Ledger, step: int) -> tuple["TaskState", list[str]]:
        """返回 (新状态, 发生了哪些变化)。不改自己，校验不过时抛 ChangeRejected。"""
        draft = self.model_copy(deep=True)
        # 行动由系统记录，沿用同一份：同一批里还在执行的工具要往里面填结果
        draft.moves = self.moves
        errors: list[str] = []
        if change.understanding:
            draft.understanding = change.understanding
        draft.constraints += [c for c in dict.fromkeys(change.constraints) if c and c not in draft.constraints]
        for subgoal in change.subgoals:
            _upsert(draft.subgoals, Subgoal, subgoal, errors)
        for claim in change.claims:
            draft._change_claim(claim, ledger, errors)
        for gap in change.gaps:
            _upsert(draft.gaps, Gap, gap, errors)
        errors += draft._broken_links()
        if errors:
            raise ChangeRejected(errors)

        changes = compare(self, draft)
        if changes:
            draft.progressed_at = step
            # 说过可以收尾之后又有变化，之前的判断作废
            draft.outcome = None
        draft.noted_at = step
        draft.revisions.append(Revision(step=step, thought=change.thought, changes=changes))
        return draft, changes

    def _change_claim(self, patch: ClaimPatch, ledger: Ledger, errors: list[str]) -> None:
        old_text = self.claims[patch.id].text if patch.id in self.claims else None
        claim = _upsert(self.claims, Claim, patch, errors, exclude={"support", "against", "drop_sources"})
        if claim is None:
            return
        dropped = set(patch.drop_sources)
        claim.support = [quote for quote in claim.support if quote.source not in dropped]
        claim.against = [quote for quote in claim.against if quote.source not in dropped]
        if claim.text != old_text:
            # 结论换了说法，原来的核对结果不能沿用
            for quote in (*claim.support, *claim.against):
                quote.verdict = "unchecked"
        for quotes, given in ((claim.support, patch.support), (claim.against, patch.against)):
            for item in given:
                if problem := ledger.check_quote(item.source, item.quote):
                    errors.append(f"{claim.id}：{problem}")
                elif not any(q.source == item.source and q.quote == item.quote for q in quotes):
                    quotes.append(Quote(source=item.source, quote=item.quote))

    def _broken_links(self) -> list[str]:
        errors = []
        for items, what in ((self.subgoals, "子目标"), (self.claims, "结论"), (self.gaps, "缺口")):
            if len(items) > _ITEMS_MAX:
                errors.append(f"{what}超过 {_ITEMS_MAX} 条，合并后再记")
        for subgoal in self.subgoals.values():
            errors += [f"{subgoal.id} 依赖的 {i} 不存在" for i in subgoal.after if i not in self.subgoals]
        for claim in self.claims.values():
            linked = (*claim.based_on, *claim.conflicts_with)
            errors += [f"{claim.id} 提到的结论 {i} 不存在" for i in linked if i not in self.claims]
            if claim.subgoal and claim.subgoal not in self.subgoals:
                errors.append(f"{claim.id} 所属的子目标 {claim.subgoal} 不存在")
        if errors:
            return errors
        if loop := _find_loop({s.id: s.after for s in self.subgoals.values()}):
            errors.append(f"子目标互相依赖成了圈：{loop}")
        if loop := _find_loop({c.id: c.based_on for c in self.claims.values()}):
            errors.append(f"结论互相证明成了圈：{loop}")
        return errors


class Workspace(BaseModel):
    """一个会话的工作台，和上下文一起存。"""

    ledger: Ledger = Field(default_factory=Ledger)
    task: TaskState | None = None
    # 上一个没做完的任务，用户说“继续”时接着做
    previous: TaskState | None = None

    def begin(self, goal: str) -> TaskState:
        """新的提问就是新的任务。中间插一句闲聊，不影响之后再接着做。"""
        last = self.task
        if last is not None and last.structured:
            finished = last.outcome in (Outcome.ANSWERED, Outcome.UNANSWERABLE) and not last.stopped_by
            self.previous = None if finished else last
        self.ledger.forget_texts(self.previous.used_sources() if self.previous else ())
        self.task = TaskState(goal=goal)
        return self.task

    def resume(self) -> bool:
        """接着做上一个任务：目标还是原来的，用户这句话算补充。"""
        if self.previous is None or self.task is None:
            return False
        current, resumed = self.task, self.previous
        offset = resumed.steps
        for move in current.moves:
            move.step += offset
        resumed.moves += current.moves
        resumed.followups.append(current.goal)
        resumed.steps = offset + current.steps
        resumed.progressed_at = resumed.noted_at = resumed.steps
        resumed.outcome, resumed.stopped_by, resumed.unresolved = None, None, ""
        self.task, self.previous = resumed, None
        return True


def compare(before: TaskState, after: TaskState) -> list[str]:
    """只报实质变化。只改措辞不算进展，否则反复改笔记也能躲过停滞检查。"""
    changes = [f"新增约束：{c}" for c in after.constraints if c not in before.constraints]
    for name, old, new in (("子目标", before.subgoals, after.subgoals), ("缺口", before.gaps, after.gaps)):
        for item in new.values():
            if item.id not in old:
                changes.append(f"新增{name} {item.id}：{item.text}")
            elif old[item.id].status != item.status:
                changes.append(f"{name} {item.id}：{STATUS[old[item.id].status]} → {STATUS[item.status]}")
    was, now = before.standings(), after.standings()
    for claim_id, standing in now.items():
        if claim_id not in was:
            changes.append(f"新增结论 {claim_id}（{standing}）：{after.claims[claim_id].text}")
        elif was[claim_id] != standing:
            changes.append(f"结论 {claim_id}：{was[claim_id]} → {standing}")
    return changes


def _upsert[T: BaseModel](
    items: dict[str, T], kind: type[T], patch: Any, errors: list[str], exclude: set[str] | None = None
) -> T | None:
    """编号由模型自己起，这样同一批里就能互相引用。没见过就新建，见过就只改给了的字段。"""
    given = patch.model_dump(exclude=exclude, exclude_none=True)
    item = items.get(patch.id)
    if item is None:
        if not given.get("text"):
            errors.append(f"{patch.id} 是新的，要写 text")
            return None
        item = items[patch.id] = kind(**given)
        return item
    for key, value in given.items():
        setattr(item, key, value)
    return item


def _find_loop(links: dict[str, list[str]]) -> str | None:
    finished: set[str] = set()

    def walk(node: str, path: list[str]) -> str | None:
        if node in path:
            return " → ".join([*path[path.index(node):], node])
        if node in finished:
            return None
        for following in links[node]:
            if loop := walk(following, [*path, node]):
                return loop
        finished.add(node)
        return None

    return next((loop for node in links if (loop := walk(node, []))), None)
