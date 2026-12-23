"""一次运行里工具调用的客观事实：序号、批次、真正的起止时刻。

时刻由工具集在进出工具体时记录，事件流只负责投影，SSE 和落库用的是同一份数。
"""

from dataclasses import dataclass

from ragent_agent.clock import now_ms


@dataclass
class ToolFact:
    index: int
    started_at: int | None = None
    ended_at: int | None = None


class RunFacts:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self._started_at = now_ms()
        self._duration: int | None = None
        self._tools: dict[str, ToolFact] = {}
        self._batches = 0

    def tool(self, call_id: str) -> ToolFact:
        return self._tools.setdefault(call_id, ToolFact(len(self._tools)))

    def mark_started(self, call_id: str) -> None:
        self.tool(call_id).started_at = now_ms()

    def mark_ended(self, call_id: str) -> None:
        self.tool(call_id).ended_at = now_ms()

    def next_batch(self) -> str:
        batch_id = f"{self.run_id}-{self._batches}"
        self._batches += 1
        return batch_id

    def settle(self) -> int:
        """本次运行的耗时，只认第一次，SSE 和落库才对得上。"""
        if self._duration is None:
            self._duration = now_ms() - self._started_at
        return self._duration
