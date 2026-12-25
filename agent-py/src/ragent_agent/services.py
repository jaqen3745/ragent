"""进程内的长期对象：连接池、模型、各服务。"""

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from ragent_agent.agent.business import BusinessTools
from ragent_agent.agent.factory import AgentFactory
from ragent_agent.agent.mcp import McpServers
from ragent_agent.agent.model import build_chat_model
from ragent_agent.agent.plain_model import PlainModel
from ragent_agent.chat.guard import InputGuard
from ragent_agent.chat.service import ChatService
from ragent_agent.chat.store import ConversationStore
from ragent_agent.chat.tasks import TaskManager
from ragent_agent.config import Settings
from ragent_agent.explorer import Explorer
from ragent_agent.ids import create_snowflake
from ragent_agent.knowledge.repository import KnowledgeRepository
from ragent_agent.knowledge.space import KnowledgeSpace
from ragent_agent.llm.router import ModelRouter
from ragent_agent.memory.compactor import Compactor
from ragent_agent.memory.judge import MemoryJudge
from ragent_agent.memory.limits import MemoryLimits
from ragent_agent.memory.repository import MemoryRepository
from ragent_agent.memory.service import MemoryService
from ragent_agent.retrieval.facade import KnowledgeSearch
from ragent_agent.retrieval.plain_rag import PlainRag
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.retrieval.settings import RetrievalSettings
from ragent_agent.task.store import TaskStore
from ragent_agent.task.tools import TaskTools
from ragent_agent.task.verify import ClaimVerifier
from ragent_agent.tools import load_tools
from ragent_agent.tools.mall.store import Mall
from ragent_agent.trace.store import TraceMode, TraceStore
from ragent_agent.tracing import Tracing

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Services:
    settings: Settings
    pool: AsyncConnectionPool
    redis: Redis
    chat: ChatService
    factory: AgentFactory
    search: KnowledgeSearch
    tasks: TaskManager
    router: ModelRouter
    space: KnowledgeSpace
    explorer: Explorer
    records: TaskStore


@asynccontextmanager
async def open_services(settings: Settings):
    pool_size = int(settings.get("spring.datasource.hikari.maximum-pool-size", 10))
    # 配置有问题在这里就报，不等第一个请求
    retrieval = RetrievalSettings.from_config(settings)
    guarded = InputGuard.is_enabled(settings)
    tools = load_tools()
    tracing = Tracing(settings.agent.trace, "ragent-agent")
    redis = Redis(**settings.redis_params)
    async with (
        AsyncConnectionPool(kwargs=settings.pg_params, min_size=2, max_size=pool_size, open=False) as pool,
        redis,
        httpx.AsyncClient() as http,
    ):
        ids = await create_snowflake(redis)
        store = ConversationStore(pool, ids)
        mall = Mall(settings.mall_params, ids, order_timeout_minutes=settings.agent.mall.order_timeout_minutes,
                    scan_seconds=settings.agent.mall.scan_seconds)
        tasks = TaskManager(redis)
        repository, router = RetrievalRepository(pool), ModelRouter(settings.ai, http, tracing)
        model, limits = build_chat_model(settings), MemoryLimits.of(settings.agent.memory)
        plain = PlainModel(model, settings.agent.chat.provider, tracing)
        memory = MemoryService(
            MemoryRepository(pool, ids), MemoryJudge(pool, plain, limits.memory_max), redis, ids, limits
        )
        search = KnowledgeSearch(repository, router, retrieval, tracing)
        space = KnowledgeSpace(KnowledgeRepository(pool), repository, search.engine, router, retrieval, tracing)
        records = TaskStore(pool)
        factory = AgentFactory(
            pool=pool, model=model, memory=memory, compactor=Compactor(pool, ids, plain, limits), settings=settings.agent, repository=repository,
            search=search, tools=BusinessTools(tools, http, mall, McpServers(settings.agent.mcp.servers)),
            task_tools=TaskTools(space, search, include_doc_name=retrieval.include_doc_name),
            verifier=ClaimVerifier(router), tracing=tracing,
        )
        explorer = Explorer(factory, PlainRag(search, model, settings.agent,
                                              include_doc_name=retrieval.include_doc_name, tracing=tracing), ids, tracing)
        chat = ChatService(
            pool=pool, ids=ids, store=store, tasks=tasks, factory=factory, memory=memory, records=records,
            guard=InputGuard(router, store, enabled=guarded, tracing=tracing), tracing=tracing,
            trace_mode=TraceMode(redis), traces=TraceStore(pool),
            timeout_seconds=settings.agent.sse_timeout_ms / 1000,
        )
        tasks.start()
        await mall.start()
        log.info("Agent 服务就绪, 模型: %s, 工具: %s 个, 机器号: %s-%s", settings.agent.chat.model, len(tools),
                 ids.datacenter_id, ids.worker_id)
        try:
            yield Services(settings, pool, redis, chat, factory, search, tasks, router, space, explorer, records)
        finally:
            await chat.drain()
            await tasks.close()
            await mall.close()
            tracing.shutdown()
