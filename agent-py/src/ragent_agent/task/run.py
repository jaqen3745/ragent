"""一次运行中的任务：记录行动，发现停滞和超限。这里的判断不受模型左右。"""

import json
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from ragent_agent.config import TaskSettings
from ragent_agent.task.citations import CitationFilter
from ragent_agent.task.ledger import Ledger
from ragent_agent.task.review import MEANING, assess, review
from ragent_agent.task.state import (
    SOLID,
    Move,
    Outcome,
    Resume,
    Revision,
    Standing,
    StateChange,
    TaskState,
    Workspace,
)
from ragent_agent.task.verify import ClaimVerifier
from ragent_agent.trace.checks import ADOPT, CITE
from ragent_agent.tracing import Tracing

_ARGS_MAX = 200
# 攒了几次新发现还没整理就提醒
_UNNOTED = 3
_CLOSE_TO_LIMIT = 3
_REJECTIONS_MAX = 3
# 留给最后写回答的时间占总时限的比例
_ANSWER_SHARE = 0.2

STOP_REASONS = {
    "steps": "已达到最大处理步数",
    "time": "已达到处理时限",
    "tokens": "已达到用量上限",
    "stall": "连续多步没有新进展",
}


class TaskRun:
    def __init__(self, workspace: Workspace, settings: TaskSettings, verifier: ClaimVerifier | None, *,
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
        """已经连续几步没有新内容、认知也没有变化。"""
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
        if fresh:
            self.state.progressed_at = self.state.steps

    def record_result(self, tool: str, title: str, args: Mapping[str, Any], text: str) -> None:
        """业务工具的结果也是依据。同样的查询可以反复做，状态可能变了。"""
        source, fresh = self.ledger.add_result(title, text)
        self.close(self.start(tool, tool, args), "done", [source], int(fresh))

    def record_failure(self, tool: str, args: Mapping[str, Any]) -> None:
        self.close(self.start(tool, tool, args), "failed")

    # ---------------------------------------------------------------- 认知
    def resume(self, which: Resume) -> bool:
        """接着做之前的任务。已经接上了再说一遍也算成功，模型整批重交时会再带上。"""
        if not self._resumed and self.workspace.resume(which):
            self._resumed = True
            self._offset = self.state.steps - self._run_step
        return self._resumed

    def change(self, change: StateChange) -> list[str]:
        """不合法时抛 ChangeRejected，状态不变。"""
        self.workspace.task, changes = self.state.apply(change, self.ledger, self.state.steps)
        return self.workspace.limit(change.constraints, change.lifted) + changes

    async def finish(self, outcome: Outcome, unresolved: str) -> list[str]:
        """核对能不能按这个完成情况收尾，返回对不上的地方。

        退回几次还不改，就按状态推断的完成情况放行，不和它一直耗下去，也不采信它的说法。
        """
        failures = await self._verifier.check(self.state, self.ledger) if self._verifier else []
        if failures:
            self.state.revisions.append(Revision(step=self.state.steps, thought="核对依据", changes=failures))
        problems = review(self.state, outcome)
        if problems and self._rejections < _REJECTIONS_MAX:
            self._rejections += 1
            return [*failures, *problems]
        self.state.outcome = assess(self.state) if problems else outcome
        self.state.unresolved = unresolved
        return []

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
        if self._rejections >= _REJECTIONS_MAX:
            notes.append("收尾核对多次没通过，完成情况按记录推断")
        return notes

    def settle(self) -> Outcome:
        """运行结束时的完成情况。"""
        if self.state.outcome is None:
            self.state.outcome = assess(self.state)
        return self.state.outcome

    # ---------------------------------------------------------------- 提醒
    def reminders(self) -> list[str]:
        """只说看到的情况，怎么办由模型定。"""
        state, found = self.state, []
        if state.outcome is not None:
            return ["已经核对过可以收尾，直接写回答"]
        if self.idle_steps >= self._settings.stall_warn:
            left = self._settings.stall_stop - self.idle_steps
            found.append(f"最近 {self.idle_steps} 步没有新内容，认知也没有变化，再过 {left} 步会强制收尾。"
                         "换一种找法、换个子目标，或者用已有依据收尾")
        unnoted = sum(1 for move in state.moves if move.step > state.noted_at and move.fresh)
        if unnoted >= _UNNOTED:
            found.append(f"有 {unnoted} 次行动的新发现还没整理，用 update_task 记下结论和缺口，旧的检索结果之后可能被清掉")
        shaken = [i for i, standing in state.standings().items() if standing is Standing.SHAKEN]
        if shaken:
            found.append(f"{'、'.join(shaken)} 的前提已经不成立，要重新判断")
        if self.steps_left <= _CLOSE_TO_LIMIT or time.monotonic() - self._started > self._seconds * 0.8:
            found.append("快到执行上限了，先保住最重要的结论，准备收尾")
        if state.subgoals and not state.open_subgoals() and any(s in SOLID for s in state.standings().values()):
            found.append("子目标都了结了，可以用 finish_task 核对后收尾")
        return found
