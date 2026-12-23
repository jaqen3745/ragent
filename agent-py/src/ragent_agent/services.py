"""进程内的长期对象：连接池、模型、各服务。"""

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from ragent_agent.agent.factory import AgentFactory
from ragent_agent.agent.mcp import McpServers
from ragent_agent.agent.model import build_chat_model
from ragent_agent.agent.plain_model import PlainModel
from ragent_agent.chat.gate import RunGate
from ragent_agent.chat.service import ChatService
from ragent_agent.chat.store import ConversationStore
from ragent_agent.chat.tasks import TaskManager
from ragent_agent.config import Settings
from ragent_agent.ids import create_snowflake
from ragent_agent.llm.router import ModelRouter
from ragent_agent.memory.compactor import Compactor
from ragent_agent.memory.judge import MemoryJudge
from ragent_agent.memory.limits import MemoryLimits
from ragent_agent.memory.repository import MemoryRepository
from ragent_agent.memory.service import MemoryService
from ragent_agent.retrieval.facade import KnowledgeSearch
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.retrieval.settings import RetrievalSettings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Services:
    settings: Settings
    pool: AsyncConnectionPool
    redis: Redis
    store: ConversationStore
    chat: ChatService
    factory: AgentFactory
    tasks: TaskManager


@asynccontextmanager
async def open_services(settings: Settings):
    pool_size = int(settings.get("spring.datasource.hikari.maximum-pool-size", 10))
    retrieval = RetrievalSettings.from_config(settings)
    redis = Redis(**settings.redis_params)
    async with (
        AsyncConnectionPool(kwargs=settings.pg_params, min_size=2, max_size=pool_size, open=False) as pool,
        redis,
        httpx.AsyncClient() as http,
    ):
        ids = await create_snowflake(redis)
        gate = RunGate(redis, settings.agent.max_concurrent_runs_per_user)
        store = ConversationStore(pool, ids, gate)
        tasks = TaskManager(redis)
        repository = RetrievalRepository(pool)
        model, limits = build_chat_model(settings), MemoryLimits.of(settings.agent.memory)
        plain = PlainModel(model, settings.agent.chat.provider)
        memory = MemoryService(
            MemoryRepository(pool, ids), MemoryJudge(pool, plain, limits.memory_max), redis, ids, limits
        )
        factory = AgentFactory(
            pool=pool, model=model, memory=memory, compactor=Compactor(pool, ids, plain, limits), settings=settings.agent, repository=repository,
            search=KnowledgeSearch(repository, ModelRouter(settings.ai, http), retrieval),
            mcp=McpServers(settings.agent.mcp.servers),
        )
        chat = ChatService(
            pool=pool, ids=ids, store=store, gate=gate, tasks=tasks, factory=factory, memory=memory,
            timeout_seconds=settings.agent.sse_timeout_ms / 1000,
        )
        tasks.start()
        log.info("Agent 服务就绪, 模型: %s, 机器号: %s-%s", settings.agent.chat.model, ids.datacenter_id, ids.worker_id)
        try:
            yield Services(settings, pool, redis, store, chat, factory, tasks)
        finally:
            await chat.drain()
            await tasks.close()
