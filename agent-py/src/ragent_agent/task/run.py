"""一次运行中的任务：记录行动，发现停滞和超限。这里的判断不受模型左右。"""

import asyncio
import json
import re
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal

from ragent_agent.config import TaskSettings
from ragent_agent.task.citations import (
    CORRECTIONS_TITLE,
    CitationFilter,
    likely_sources,
    render_sources,
)
from ragent_agent.task.ledger import Ledger, Source
from ragent_agent.task.review import MEANING, assess, review
from ragent_agent.task.state import (
    SOLID,
    Finding,
    Move,
    Outcome,
    Plan,
    Resume,
    Revision,
    Standing,
    TaskState,
    Workspace,
)
from ragent_agent.task.verify import ClaimCheck, Verifier
from ragent_agent.trace.checks import ADOPT, CITE
from ragent_agent.tracing import Tracing

_ARGS_MAX = 200
# 几步有新发现还没整理就提醒；再查几步还不整理，就不算有进展了
_UNNOTED = 3
_WANDER = 3
_LOOKUPS = frozenset({"search_knowledge", "read_knowledge", "browse_knowledge", "related_knowledge"})
# 开头几步之内提醒列计划
_PLAN_BY = 3
_CONNECTORS = re.compile(r"以及|分别|顺便|另外|还有|同时|然后|再帮|对比|比较|一共|合计|各自|哪几|都要")
_VERSION = re.compile(r"[（(][^（）()]*(?:版|年|修订|试行|\d{4})[^（）()]*[）)]|20\d\d\s*年?版?|[vV]\d+(?:\.\d+)*|\.[A-Za-z]+$|\s+")
_NAME_MIN = 3
_CLOSE_TO_LIMIT = 3
_REJECTIONS_MAX = 3
# 留给最后写回答的时间占总时限的比例
_ANSWER_SHARE = 0.2

_COVERAGE = {
    "full": Outcome.ANSWERED, "part": Outcome.PARTIAL, "none": Outcome.INSUFFICIENT, "clash": Outcome.CONFLICTING,
}

STOP_REASONS = {
    "steps": "已达到最大处理步数",
    "time": "已达到处理时限",
    "tokens": "已达到用量上限",
    "stall": "连续多步没有新进展",
}


class TaskRun:
    def __init__(self, workspace: Workspace, settings: TaskSettings, verifier: Verifier | None, *,
                 max_steps: int, timeout_seconds: float):
        if workspace.task is None:
            raise ValueError("工作台里没有任务")
        self.workspace = workspace
        self._settings = settings
        self._verifier = verifier
        self._max_steps = max_steps
        # 要赶在事件流超时之前把回答写完
        self._seconds = min(settings.max_seconds, timeout_seconds * (1 - _ANSWER_SHARE))
        self._started = time.monotonic()
        self._run_step = 0
        self._offset = workspace.task.steps
        self._rejections = 0
        # 写好的回答里和依据对不上的。None 表示还没核对
        self._errors: list[str] | None = None
        self._rewritten = False
        self._resumed = False
        self._spent = 0
        self.tokens = 0
        # 太长时收起来的步骤数
        self.folded = 0

    @property
    def state(self) -> TaskState:
        assert self.workspace.task is not None
        return self.workspace.task

    @property
    def ledger(self) -> Ledger:
        return self.workspace.ledger

    # ---------------------------------------------------------------- 步数和上限
    def enter_step(self, run_step: int, tokens: int) -> None:
        """每次请求模型前调用。"""
        self._run_step = run_step
        self.tokens = self._spent + tokens
        self.state.steps = self._offset + run_step

    def restart(self) -> None:
        """出错后从最近的进度再来一次。框架会从头数步数和用量，这里要接着数。"""
        self._offset, self._spent = self.state.steps, self.tokens
        self._max_steps -= self._run_step
        self._run_step = 0

    @property
    def idle_steps(self) -> int:
        """已经连续几步没有推进。"""
        return max(self.state.steps - 1 - self.state.progressed_at, 0)

    @property
    def steps_left(self) -> int:
        return max(self._max_steps - self._run_step, 0)

    def stop_reason(self) -> str | None:
        """该不该强制收尾。一旦叫停就不再放开。"""
        if self.state.stopped_by is None:
            if self._run_step > self._max_steps:
                self.state.stopped_by = "steps"
            elif time.monotonic() - self._started > self._seconds:
                self.state.stopped_by = "time"
            elif self.tokens > self._settings.max_tokens:
                self.state.stopped_by = "tokens"
            elif self.idle_steps >= self._settings.stall_stop:
                self.state.stopped_by = "stall"
        return self.state.stopped_by

    # ---------------------------------------------------------------- 行动
    def start(self, tool: str, way: str, args: Mapping[str, Any]) -> Move:
        """执行前就记下来，同一批里并行的重复调用才查得出来。"""
        given = {key: value for key, value in args.items() if value not in (None, "", [])}
        text = json.dumps(given, ensure_ascii=False, sort_keys=True)
        move = Move(step=self.state.steps, tool=tool, way=way, args=text[:_ARGS_MAX],
                    signature=f"{way}:{' '.join(text.lower().split())}")
        self.state.moves.append(move)
        return move

    def earlier(self, move: Move) -> Move | None:
        """这个任务里做过的同样的事。失败过的可以重试。"""
        return next(
            (m for m in self.state.moves
             if m is not move and m.signature == move.signature and m.status in ("running", "done")), None
        )

    def close(self, move: Move, status: Literal["done", "failed", "repeated"], sources: Sequence[str] = (),
              fresh: int = 0) -> None:
        move.status, move.sources, move.fresh = status, list(sources), fresh
        # 一直翻新资料却不整理，不算进展，否则漫无目的地查也不会被叫停
        if fresh and (move.tool not in _LOOKUPS or self._unnoted_steps() <= _WANDER):
            self.state.progressed_at = self.state.steps

    def record_result(self, tool: str, title: str, args: Mapping[str, Any], text: str) -> None:
        """业务工具的结果也是依据。同样的查询可以反复做，状态可能变了。"""
        source, fresh = self.ledger.add_result(title, text)
        self.close(self.start(tool, tool, args), "done", [source], int(fresh))

    def record_failure(self, tool: str, args: Mapping[str, Any]) -> None:
        self.close(self.start(tool, tool, args), "failed")

    # ---------------------------------------------------------------- 认知
    def resume(self, which: Resume) -> bool:
        """接着做之前的任务。已经接上了再说一遍也算成功。"""
        if not self._resumed and self.workspace.resume(which):
            self._resumed = True
            self._offset = self.state.steps - self._run_step
        return self._resumed

    def plan(self, plan: Plan) -> list[str]:
        """不合法时抛 ChangeRejected，状态不变。"""
        self.workspace.task, changes = self.state.plan(plan, self.state.steps)
        return self.workspace.limit(plan.constraints, plan.lifted) + changes

    def note(self, finding: Finding) -> list[str]:
        """不合法时抛 ChangeRejected，状态不变。"""
        self.workspace.task, changes = self.state.note(finding, self.ledger, self.state.steps)
        return changes

    async def finish(self, outcome: Outcome, unresolved: str) -> tuple[list[str], list[str]]:
        """核对能不能按这个完成情况收尾。返回 (对不上、要先处理的, 可以收尾但写回答时要注意的)。

        退回几次还不改，就按状态推断的完成情况放行，不和它一直耗下去，也不采信它的说法。
        """
        checked, unanswered = ClaimCheck(), []
        if self._verifier:
            checked, unanswered = await asyncio.gather(
                self._verifier.check_claims(self.state, self.ledger), self._verifier.check_goal(self.workspace))
        problems = [*checked.problems, *review(self.state, outcome), *unanswered]
        if found := [*checked.problems, *checked.partly, *unanswered]:
            self.state.revisions.append(Revision(step=self.state.steps, thought="核对", changes=found))
        if problems and self._rejections < _REJECTIONS_MAX:
            self._rejections += 1
            return problems, list(checked.partly)
        self.state.outcome = assess(self.state) if problems else outcome
        self.state.unresolved = unresolved
        weak = [i for i, standing in self.state.standings().items() if standing in (Standing.HYPOTHESIS, Standing.SHAKEN)]
        return [], [*checked.partly, *([f"{'、'.join(weak)} 站不住，回答里不要当成事实说"] if weak else [])]

    @property
    def holds_answer(self) -> bool:
        """列过计划的任务，写的回答要不要先扣住，核对过再给用户看。

        结论还没核对就开始写的一定扣住，不然核对就被绕过去了。核对过结论的，打开 hold-answer 才扣。
        被叫停的来不及改了，写到哪就给到哪。
        """
        checks = self.state.outcome is None or (self._verifier is not None and self._settings.hold_answer)
        return bool(self.state.subgoals) and self.state.stopped_by is None and checks

    async def before_answer(self, answer: str) -> list[str]:
        """回答给用户看之前的核对，返回要先处理的问题。先看查清楚没有，再看写出来的和依据对不对得上。"""
        self._errors = None
        if not self.holds_answer:
            return []
        # 没调用 finish_task 就开始回答的，系统替它核对
        if self.state.outcome is None and (problems := (await self.finish(assess(self.state), ""))[0]):
            return problems
        citations = CitationFilter(self.ledger.sources.__contains__)
        text = citations.feed(answer) + citations.flush()
        self._errors = await self._find_errors(text, self._cited(text, citations))
        if not self._errors or self._rewritten:
            return []
        # 只退一次。还有错就照常给用户，末尾写上更正
        self._rewritten = True
        self._note_check([f"退回重写：{error}" for error in self._errors])
        return [f"{error}（对照原文看一遍，写错了就直接写对的；没写错就照原样再写一遍，不用解释为什么没改）" for error in self._errors]

    @property
    def errors(self) -> list[str]:
        """回答发出前后核对出来、要告诉用户的错处。"""
        return self._errors or []

    async def closing(self, answer: str, citations: CitationFilter) -> str:
        """回答写完了，返回由系统接在后面的内容：更正和来源清单。"""
        cited = self._cited(answer, citations)
        if self._errors is None:
            self._errors = await self._review(answer, cited)
        if self._errors:
            self.state.outcome = Outcome.UNCERTAIN
            self._note_check([f"更正：{error}" for error in self._errors])
        self.settle()
        text = CORRECTIONS_TITLE + "\n".join(f"- {error}" for error in self._errors) if self._errors else ""
        return text + render_sources(answer, cited, self.ledger, self.state)

    async def _review(self, answer: str, cited: list[str]) -> list[str]:
        """没扣住的回答，发完再核对。没列计划的，完成情况也按核对结果定。"""
        if self._verifier is None or not cited:
            return []
        if self.state.subgoals or self.state.stopped_by:
            return await self._find_errors(answer, cited)
        errors, coverage = await asyncio.gather(
            self._find_errors(answer, cited), self._verifier.coverage(self.workspace, answer))
        if coverage:
            self.state.outcome = _COVERAGE[coverage]
        return errors

    async def _find_errors(self, answer: str, cited: list[str]) -> list[str]:
        return await self._verifier.find_errors(self.workspace, answer, cited) if self._verifier and cited else []

    def _cited(self, answer: str, citations: CitationFilter) -> list[str]:
        """回答引用了哪些来源。一个都没标的由系统补上。"""
        if not citations.cited:
            seen = dict.fromkeys(i for move in self.state.moves for i in move.sources)
            citations.adopt(likely_sources(answer, self.ledger, seen))
        return citations.cited

    def _note_check(self, changes: list[str]) -> None:
        self.state.revisions.append(Revision(step=self.state.steps, thought="核对回答", changes=changes))

    def trail(self, tracing: Tracing, citations: CitationFilter) -> list[str]:
        """收尾时把依据的去向补进链路：看到的里面采用了哪些、引用了哪些。返回值得注意的事。"""
        sources = self.ledger.sources
        # 只算这个任务看到的，早先任务的编号也在登记簿里
        seen = [sources[i] for i in dict.fromkeys(i for move in self.state.moves for i in move.sources)]
        if seen:
            if self.state.claims:
                with tracing.stage(ADOPT, seen) as stage:
                    used = self.state.used_sources()
                    stage.keep(source for source in seen if source.id in used)
            with tracing.stage(CITE, seen) as stage:
                stage.keep(sources[i] for i in citations.cited)
        outcome = self.settle()
        notes = [] if outcome is Outcome.ANSWERED else [f"没有完整回答：{MEANING[outcome]}"]
        if self.state.stopped_by:
            notes.append(f"被强制收尾：{STOP_REASONS[self.state.stopped_by]}")
        if citations.dropped:
            notes.append(f"去掉了不存在的引用：{'、'.join(citations.dropped)}")
        if citations.adopted:
            notes.append("回答没有标引用，出处是按字面补的")
        if self._rejections >= _REJECTIONS_MAX:
            notes.append("收尾核对多次没通过，完成情况按记录推断")
        return notes

    def settle(self) -> Outcome:
        """运行结束时的完成情况。"""
        if self.state.outcome is None:
            self.state.outcome = assess(self.state)
        return self.state.outcome

    # ---------------------------------------------------------------- 提醒
    @property
    def quiet(self) -> bool:
        """会话刚开始，没有要提醒的，用户的提问里什么都有。"""
        space = self.workspace
        return not (self.state.moves or self.state.structured or space.previous or space.unfinished
                    or space.constraints or self.reminders())

    def reminders(self) -> list[str]:
        """只说看到的情况，怎么办由模型定。"""
        state, found = self.state, []
        if state.outcome is not None:
            return ["已经核对过可以收尾，直接写回答"]
        if self.idle_steps >= self._settings.stall_warn:
            left = self._settings.stall_stop - self.idle_steps
            found.append(f"最近 {self.idle_steps} 步认知没有推进，再过 {left} 步会强制收尾。"
                         "把有用的发现记下来，换一种找法、换个子目标，或者用已有依据收尾")
        if not state.subgoals and state.steps <= _PLAN_BY and several(state.goal):
            found.append("这个问题里不止一件事。先用 plan_task 逐条列出来，免得漏掉")
        if (unnoted := self._unnoted_steps()) >= _UNNOTED:
            found.append(f"已经查了 {unnoted} 步还没有记录。现在就能回答的，直接回答；还要接着查的，"
                         "先用 note_finding 把有用的逐条记下来，旧的检索结果之后会被清掉")
        used = state.used_sources()
        for titles in versions(s for i, s in self.ledger.sources.items() if s.text and i not in used):
            found.append(f"{'、'.join(f'《{title}》' for title in titles)} 像是同一份资料的不同版本，看清现在用的是哪一份")
        shaken = [i for i, standing in state.standings().items() if standing is Standing.SHAKEN]
        if shaken:
            found.append(f"{'、'.join(shaken)} 的前提已经不成立，要重新判断")
        if self.steps_left <= _CLOSE_TO_LIMIT or time.monotonic() - self._started > self._seconds * 0.8:
            found.append("快到执行上限了，先保住最重要的结论，准备收尾")
        if state.subgoals and not state.open_subgoals() and any(s in SOLID for s in state.standings().values()):
            found.append("子目标都了结了，可以用 finish_task 核对后收尾")
        return found

    def _unnoted_steps(self) -> int:
        """上次整理之后，有几步查到了新内容。"""
        return len({move.step for move in self.state.moves if move.step > self.state.noted_at and move.fresh})


def several(goal: str) -> bool:
    """问题里像是不止一件事。只用来提醒，看错了也没关系。"""
    return len(re.findall(r"[？?]", goal)) > 1 or len(set(_CONNECTORS.findall(goal))) > 1 or len(re.findall(r"[，,；;、]", goal)) > 3


def versions(sources: Iterable[Source]) -> list[list[str]]:
    """名字去掉版本、年份之后一样的资料。"""
    groups: dict[str, list[str]] = {}
    for title in dict.fromkeys(source.title for source in sources if source.kind == "passage"):
        groups.setdefault(_VERSION.sub("", title), []).append(title)
    return [titles for base, titles in groups.items() if len(titles) > 1 and len(base) >= _NAME_MIN]
