"""接口共用的依赖。登录 token 由 Java 原样带过来，这里再校验一次。"""

from typing import Annotated

from fastapi import Depends, Request

from ragent_agent.auth import LoginUser, load_user
from ragent_agent.services import Services


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]


async def get_user(request: Request, services: ServicesDep) -> LoginUser:
    return await load_user(services.redis, services.pool, request.headers.get("Authorization"))


UserDep = Annotated[LoginUser, Depends(get_user)]
