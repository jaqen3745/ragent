"""运行并发控制：同一会话互斥，单个用户限制同时运行的会话数。

键名和 Java 的 AgentRunGate 相同。切换期间万一两边同时处理一个会话，后来的那个拿不到锁。
"""

import asyncio
import logging
from dataclasses import dataclass

from redis.asyncio import Redis

from ragent_agent.errors import ClientError

log = logging.getLogger(__name__)

_CONVERSATION_KEY = "ragent:agent:run-lock:{user}:{conversation}"
_PERMIT_KEY = "ragent:agent:run-permit:{user}:{slot}"
_TTL_MS = 30_000
_RENEW_SECONDS = 10

_RENEW = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('pexpire', KEYS[1], ARGV[2]) end return 0"
_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"


@dataclass(eq=False)
class Lease:
    """持有的一组锁。进程退出后没人续期，30 秒内自动失效。"""

    redis: Redis
    owner: str
    keys: list[str]
    _renewer: asyncio.Task | None = None

    def start(self) -> None:
        self._renewer = asyncio.create_task(self._renew())

    async def _renew(self) -> None:
        while True:
            await asyncio.sleep(_RENEW_SECONDS)
            for key in self.keys:
                try:
                    if not await self.redis.eval(_RENEW, 1, key, self.owner, _TTL_MS):
                        log.error("Agent 锁已丢失, key: %s, owner: %s", key, self.owner)
                except Exception:
                    log.exception("Agent 锁续期失败, key: %s", key)

    async def release(self) -> None:
        if self._renewer:
            self._renewer.cancel()
        keys, self.keys = self.keys, []
        for key in reversed(keys):
            try:
                await self.redis.eval(_RELEASE, 1, key, self.owner)
            except Exception:
                log.exception("Agent 锁释放失败, key: %s", key)


async def try_lease(redis: Redis, key: str, owner: str) -> Lease | None:
    """拿不到立刻返回 None，不等待。"""
    if not await _try_lock(redis, key, owner):
        return None
    lease = Lease(redis, owner, [key])
    lease.start()
    return lease


async def _try_lock(redis: Redis, key: str, owner: str) -> bool:
    return bool(await redis.set(key, owner, nx=True, px=_TTL_MS))


class RunGate:
    def __init__(self, redis: Redis, max_runs_per_user: int):
        self._redis = redis
        self._max_runs = max_runs_per_user

    async def acquire_run(self, user_id: str, conversation_id: str, owner: str) -> Lease:
        lease = await self.acquire_conversation(user_id, conversation_id, owner)
        try:
            for slot in range(self._max_runs):
                key = _PERMIT_KEY.format(user=user_id, slot=slot)
                if await _try_lock(self._redis, key, owner):
                    lease.keys.append(key)
                    return lease
            raise ClientError("并发会话已达上限，请稍后重试")
        except BaseException:
            await lease.release()
            raise

    async def acquire_conversation(self, user_id: str, conversation_id: str, owner: str) -> Lease:
        lease = await try_lease(self._redis, _CONVERSATION_KEY.format(user=user_id, conversation=conversation_id), owner)
        if lease is None:
            raise ClientError("当前会话正在处理中，请稍后重试")
        return lease
