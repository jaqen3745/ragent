"""与 Java 端同规则的雪花 ID。

Java 用 Hutool 的 Snowflake，机器号由 framework 的 snowflake_init.lua 从 Redis 领取。
两边共用同一张表、同一个 Redis 键，位布局和领号方式必须一致，否则会撞 ID。
"""

import threading
import time
from importlib import resources

from redis.asyncio import Redis

# Hutool Snowflake.DEFAULT_TWEPOCH
_EPOCH = 1288834974657
_SEQUENCE_MASK = 0xFFF
_MAX_MACHINE = 31
# Hutool 容忍的时钟回拨
_MAX_CLOCK_BACK_MS = 2000


class Snowflake:
    def __init__(self, worker_id: int, datacenter_id: int, clock=None):
        if not (0 <= worker_id <= _MAX_MACHINE and 0 <= datacenter_id <= _MAX_MACHINE):
            raise ValueError(f"机器号越界: worker={worker_id}, datacenter={datacenter_id}")
        self.worker_id = worker_id
        self.datacenter_id = datacenter_id
        self._clock = clock or (lambda: time.time_ns() // 1_000_000)
        self._lock = threading.Lock()
        self._last = -1
        self._sequence = 0

    def next_id(self) -> str:
        with self._lock:
            now = self._clock()
            if now < self._last:
                if self._last - now > _MAX_CLOCK_BACK_MS:
                    raise RuntimeError(f"时钟回拨 {self._last - now}ms，拒绝生成 ID")
                now = self._last
            if now == self._last:
                self._sequence = (self._sequence + 1) & _SEQUENCE_MASK
                if self._sequence == 0:
                    now = self._wait_after(self._last)
            else:
                self._sequence = 0
            self._last = now
            return str(
                (now - _EPOCH) << 22 | self.datacenter_id << 17 | self.worker_id << 12 | self._sequence
            )

    def _wait_after(self, last: int) -> int:
        now = self._clock()
        while now <= last:
            now = self._clock()
        return now


async def create_snowflake(redis: Redis) -> Snowflake:
    """按 Java 的规则领取机器号。脚本返回 [workId, dataCenterId]。"""
    script = resources.files(__package__).joinpath("lua/snowflake_init.lua").read_text(encoding="utf-8")
    worker_id, datacenter_id = await redis.eval(script, 0)
    return Snowflake(int(worker_id), int(datacenter_id))
