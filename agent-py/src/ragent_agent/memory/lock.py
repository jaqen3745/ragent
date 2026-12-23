"""跨实例的互斥锁，保证同一用户的记忆同时只有一处在改。会话锁不在这里，由 Java 负责。"""

import asyncio
import logging
from dataclasses import dataclass

from redis.asyncio import Redis

log = logging.getLogger(__name__)

_TTL_MS = 30_000
_RENEW_SECONDS = 10

_RENEW = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('pexpire', KEYS[1], ARGV[2]) end return 0"
_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"


@dataclass(eq=False)
class Lease:
    """持有的锁。进程退出后没人续期，30 秒内自动失效。"""

    redis: Redis
    key: str
    owner: str
    _renewer: asyncio.Task | None = None

    def start(self) -> None:
        self._renewer = asyncio.create_task(self._renew())

    async def _renew(self) -> None:
        while True:
            await asyncio.sleep(_RENEW_SECONDS)
            try:
                if not await self.redis.eval(_RENEW, 1, self.key, self.owner, _TTL_MS):
                    log.error("锁已丢失, key: %s, owner: %s", self.key, self.owner)
            except Exception:
                log.exception("锁续期失败, key: %s", self.key)

    async def release(self) -> None:
        if self._renewer:
            self._renewer.cancel()
        try:
            await self.redis.eval(_RELEASE, 1, self.key, self.owner)
        except Exception:
            log.exception("锁释放失败, key: %s", self.key)


async def try_lease(redis: Redis, key: str, owner: str) -> Lease | None:
    """拿不到立刻返回 None，不等待。"""
    if not await redis.set(key, owner, nx=True, px=_TTL_MS):
        return None
    lease = Lease(redis, key, owner)
    lease.start()
    return lease
