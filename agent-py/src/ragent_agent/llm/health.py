"""按模型熔断。连续失败到阈值就停一段时间，之后放一个请求试探。"""

import time
from collections.abc import Callable
from dataclasses import dataclass

from ragent_agent.config import Selection


@dataclass
class _Health:
    failures: int = 0
    open_until: float = 0
    tripped: bool = False
    probing: bool = False


class HealthBoard:
    def __init__(self, selection: Selection, clock: Callable[[], float] = time.monotonic):
        self._threshold = selection.failure_threshold
        self._open_seconds = selection.open_duration_ms / 1000
        self._clock = clock
        self._items: dict[str, _Health] = {}

    def try_enter(self, model_id: str) -> bool:
        """能不能调这个模型。熔断到期后只放行一个试探请求。"""
        health = self._items.setdefault(model_id, _Health())
        if not health.tripped:
            return True
        if health.probing or self._clock() < health.open_until:
            return False
        health.probing = True
        return True

    def succeed(self, model_id: str) -> None:
        self._items[model_id] = _Health()

    def fail(self, model_id: str) -> None:
        health = self._items.setdefault(model_id, _Health())
        health.failures += 1
        if health.probing or health.failures >= self._threshold:
            self._items[model_id] = _Health(open_until=self._clock() + self._open_seconds, tripped=True)

    def leave(self, model_id: str) -> None:
        """没有结论就离开（取消、内容被拒），把试探名额还回去。"""
        self._items.setdefault(model_id, _Health()).probing = False
