"""识别 Java 端（Sa-Token）签发的登录态。"""

from dataclasses import dataclass

from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

DEFAULT_AVATAR = "https://avatars.githubusercontent.com/u/583231?v=4"
# sa-token.token-name；键格式见 StpLogic.splicingKeyTokenValue
_TOKEN_KEY = "Authorization:login:token:"
# Sa-Token 用负数标记被顶下线、被踢下线等状态，见 NotLoginException
_ABNORMAL = {"-1", "-2", "-3", "-4", "-5", "-6", "-7"}


class NotLoggedIn(Exception):
    pass


@dataclass(frozen=True)
class LoginUser:
    user_id: str
    username: str
    role: str
    avatar: str


async def resolve_login_id(redis: Redis, token: str | None) -> str:
    if not token or not token.strip():
        raise NotLoggedIn
    value = await redis.get(_TOKEN_KEY + token.strip())
    if value is None:
        raise NotLoggedIn
    login_id = value.decode() if isinstance(value, bytes) else value
    if not login_id or login_id in _ABNORMAL:
        raise NotLoggedIn
    return login_id


async def load_user(redis: Redis, pool: AsyncConnectionPool, token: str | None) -> LoginUser:
    login_id = await resolve_login_id(redis, token)
    async with pool.connection() as conn:
        cursor = await conn.execute(
            "SELECT id, username, role, avatar FROM t_user WHERE id = %s AND deleted = 0", (login_id,)
        )
        row = await cursor.fetchone()
    if row is None:
        raise NotLoggedIn
    return LoginUser(row[0], row[1], row[2], row[3] if row[3] and row[3].strip() else DEFAULT_AVATAR)
