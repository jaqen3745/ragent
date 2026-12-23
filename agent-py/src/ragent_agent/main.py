"""服务入口：uvicorn ragent_agent.main:app"""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ragent_agent.api import chat, conversations
from ragent_agent.api.deps import envelope
from ragent_agent.auth import NotLoggedIn
from ragent_agent.config import load_settings
from ragent_agent.errors import CLIENT_ERROR, SERVICE_ERROR, SERVICE_ERROR_MESSAGE, AppError
from ragent_agent.services import open_services

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger(__name__)

HEALTH_SECONDS = 3


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with open_services(app.state.settings) as services:
        app.state.services = services
        yield


def create_app() -> FastAPI:
    settings = load_settings()
    app = FastAPI(title="ragent-agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    prefix = settings.get("server.servlet.context-path", "")
    app.include_router(chat.router, prefix=prefix)
    app.include_router(conversations.router, prefix=prefix)

    @app.get("/healthz")
    async def healthz():
        """探活用，不需要登录。数据库或 Redis 不通时返回 503。"""
        services = app.state.services
        try:
            async with asyncio.timeout(HEALTH_SECONDS), services.pool.connection() as conn:
                await conn.execute("SELECT 1")
                await services.redis.ping()
        except Exception as e:  # noqa: BLE001
            log.error("探活失败: %s", e or type(e).__name__)
            return JSONResponse({"status": "down"}, 503)
        return {"status": "up", "running": services.tasks.running}

    @app.exception_handler(NotLoggedIn)
    async def not_logged_in(request: Request, exc: NotLoggedIn):
        return envelope(CLIENT_ERROR, "未登录或登录已过期")

    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError):
        log.warning("[%s] %s code=%s %s", request.method, request.url.path, exc.code, exc.message)
        return envelope(exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        log.warning("[%s] %s 参数不合法: %s", request.method, request.url.path,
                    [(error["loc"], error["type"]) for error in exc.errors()])
        return envelope(SERVICE_ERROR, SERVICE_ERROR_MESSAGE)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        log.error("[%s] %s", request.method, request.url.path, exc_info=exc)
        return envelope(SERVICE_ERROR, SERVICE_ERROR_MESSAGE)

    return app


app = create_app()
