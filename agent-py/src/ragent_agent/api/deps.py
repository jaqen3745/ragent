"""接口共用的依赖和响应格式。登录 token 由 Java 原样带过来，这里再校验一次。"""

from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.responses import JSONResponse

from ragent_agent.auth import LoginUser, load_user
from ragent_agent.services import Services


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]


async def get_user(request: Request, services: ServicesDep) -> LoginUser:
    return await load_user(services.redis, services.pool, request.headers.get("Authorization"))


UserDep = Annotated[LoginUser, Depends(get_user)]


def envelope(code: str, message: str | None, data: Any = None) -> JSONResponse:
    """HTTP 状态码一律 200，成败看 code。"""
    return JSONResponse(
        {"code": code, "message": message, "data": data, "requestId": None, "success": code == "0"}
    )


def ok(data: Any = None) -> JSONResponse:
    return envelope("0", None, data)
