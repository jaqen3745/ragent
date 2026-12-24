"""运行中任务的登记和停止。

停止请求可能落在别的实例上，所以走 Redis：先写标记，再广播。标记用来兜住“停止先到、任务后登记”。
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from redis.asyncio import Redis

from ragent_agent.errors import ClientError

log = logging.getLogger(__name__)

# 不和 Java 共用键名：Redisson 写的是它自己的二进制编码
_CHANNEL = "ragent:agent-py:cancel"
_CANCEL_KEY = "ragent:agent-py:cancel:{task}"
_OWNER_KEY = "ragent:agent-py:owner:{task}"
_TTL_SECONDS = 30 * 60
_RECONNECT_SECONDS = 1


@dataclass
class _Entry:
    owner: str
    cancel: Callable[[], Awaitable[None]]
    cancelled: bool = False


class TaskManager:
    def __init__(self, redis: Redis):
        self._redis = redis
        self._entries: dict[str, _Entry] = {}
        self._listener: asyncio.Task | None = None
        self._background: set[asyncio.Task] = set()

    def start(self) -> None:
        self._listener = asyncio.create_task(self._listen())

    async def close(self) -> None:
        if self._listener:
            self._listener.cancel()
            await asyncio.gather(self._listener, return_exceptions=True)

    @property
    def running(self) -> int:
        return len(self._entries)

    async def register(self, task_id: str, owner: str, cancel: Callable[[], Awaitable[None]]) -> None:
        self._entries[task_id] = _Entry(owner, cancel)
        await self._redis.set(_OWNER_KEY.format(task=task_id), owner, ex=_TTL_SECONDS)
        requester = await self._redis.get(_CANCEL_KEY.format(task=task_id))
        if requester is not None:
            self._cancel(task_id, requester.decode())

    async def unregister(self, task_id: str) -> None:
        self._entries.pop(task_id, None)
        try:
            await self._redis.delete(_OWNER_KEY.format(task=task_id), _CANCEL_KEY.format(task=task_id))
        except Exception:
            log.exception("Agent 任务注销失败, taskId: %s", task_id)

    async def cancel_by_user(self, task_id: str, user_id: str) -> None:
        owner = await self._redis.get(_OWNER_KEY.format(task=task_id))
        if owner is not None and owner.decode() != user_id:
            log.warning("拒绝越权停止任务, taskId: %s, 发起方: %s", task_id, user_id)
            # 不区分“不存在”和“不是你的”，免得停止接口被拿来探测别人的任务
            raise ClientError("任务不存在或已结束")
        await self._redis.set(_CANCEL_KEY.format(task=task_id), user_id, ex=_TTL_SECONDS)
        await self._redis.publish(_CHANNEL, f"{task_id}|{user_id}")

    def cancel_local(self, task_id: str) -> None:
        """本机发起的取消，比如用户关掉页面。"""
        if entry := self._entries.get(task_id):
            self._cancel(task_id, entry.owner)

    def _cancel(self, task_id: str, requester: str) -> None:
        entry = self._entries.get(task_id)
        if entry is None or entry.cancelled:
            return
        # 任务 ID 按时间递增、可以猜，执行端必须再核对一次属主
        if requester != entry.owner:
            log.warning("拒绝越权取消任务, taskId: %s, 发起方: %s", task_id, requester)
            return
        entry.cancelled = True
        task = asyncio.create_task(entry.cancel())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _listen(self) -> None:
        while True:
            try:
                async with self._redis.pubsub() as pubsub:
                    await pubsub.subscribe(_CHANNEL)
                    async for message in pubsub.listen():
                        if message["type"] == "message":
                            task_id, _, requester = message["data"].decode().partition("|")
                            self._cancel(task_id, requester)
            except Exception:
                log.exception("停止消息订阅中断，稍后重连")
            await asyncio.sleep(_RECONNECT_SECONDS)
