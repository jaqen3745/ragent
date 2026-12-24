"""普通响应的格式和错误处理，对话服务和入库服务共用。"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ragent_agent.errors import SERVICE_ERROR, SERVICE_ERROR_MESSAGE, AppError

log = logging.getLogger(__name__)


def envelope(code: str, message: str | None, data: Any = None) -> JSONResponse:
    """HTTP 状态码一律 200，成败看 code。"""
    return JSONResponse(
        {"code": code, "message": message, "data": data, "requestId": None, "success": code == "0"}
    )


def ok(data: Any = None) -> JSONResponse:
    return envelope("0", None, data)


def handle_errors(app: FastAPI) -> None:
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
