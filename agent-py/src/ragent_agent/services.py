"""进程内的长期对象：连接池、模型、各服务。"""

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass

from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from ragent_agent.agent.factory import AgentFactory
from ragent_agent.agent.model import build_chat_model
from ragent_agent.chat.gate import RunGate
from ragent_agent.chat.service import ChatService
from ragent_agent.chat.store import ConversationStore
from ragent_agent.chat.tasks import TaskManager
from ragent_agent.config import Settings
from ragent_agent.ids import create_snowflake

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Services:
    settings: Settings
    pool: AsyncConnectionPool
    redis: Redis
    store: ConversationStore
    chat: ChatService
    tasks: TaskManager


@asynccontextmanager
async def open_services(settings: Settings):
    pool_size = int(settings.get("spring.datasource.hikari.maximum-pool-size", 10))
    redis = Redis(**settings.redis_params)
    async with (
        AsyncConnectionPool(kwargs=settings.pg_params, min_size=2, max_size=pool_size, open=False) as pool,
        redis,
    ):
        ids = await create_snowflake(redis)
        gate = RunGate(redis, settings.agent.max_concurrent_runs_per_user)
        store = ConversationStore(pool, ids, gate)
        tasks = TaskManager(redis)
        factory = AgentFactory(pool, build_chat_model(settings), settings.agent.max_iters)
        chat = ChatService(
            pool=pool, ids=ids, store=store, gate=gate, tasks=tasks, factory=factory,
            timeout_seconds=settings.agent.sse_timeout_ms / 1000,
        )
        tasks.start()
        log.info("Agent 服务就绪, 模型: %s, 机器号: %s-%s", settings.agent.chat.model, ids.datacenter_id, ids.worker_id)
        try:
            yield Services(settings, pool, redis, store, chat, tasks)
        finally:
            await chat.drain()
            await tasks.close()
