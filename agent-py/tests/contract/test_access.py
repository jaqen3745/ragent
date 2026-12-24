"""谁能调哪些接口，密码和登录态怎么失效。都打 Java，要先设好 RAGENT_AGENT_URL。"""

import os
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psycopg
import pytest
from redis.asyncio import Redis

from ragent_agent.config import load_settings

URL = os.environ.get("RAGENT_AGENT_URL")
ROOT = Path(__file__).parents[3]
MAPPING = re.compile(r'@(Request|Get|Post|Put|Delete|Patch)Mapping(?:\((?:[^)]*?value\s*=\s*)?(?:"([^"]*)")?[^)]*\))?')
# 普通用户能用的，除了这些只有 /agent/v1/ 下的
OPEN = {
    ("GET", "/user/me"), ("PUT", "/user/password"), ("GET", "/sample-questions/random"),
    ("GET", "/knowledge-base/docs/{docId}"), ("GET", "/knowledge-base/docs/{docId}/preview"), ("GET", "/knowledge-base/docs/{docId}/file"),
}

pytestmark = pytest.mark.skipif(not URL, reason="没有设置 RAGENT_AGENT_URL")


def endpoints() -> list[tuple[str, str]]:
    """从源码里找出全部接口，新加的接口忘了限制也能查出来。"""
    found = []
    for file in ROOT.glob("*/src/main/java/**/*Controller.java"):
        prefix, body = "", file.read_text(encoding="utf-8")
        for kind, path in MAPPING.findall(body):
            if kind == "Request":
                prefix = path
            else:
                found.append((kind.upper(), prefix + path))
    return found


class Account:
    def __init__(self, http: httpx.AsyncClient, token: str = "", id: str = ""):
        self.http, self.token, self.id = http, token, id

    async def call(self, method: str, path: str, **options) -> dict:
        response = await self.http.request(method, "/api/ragent" + path, headers={"Authorization": self.token}, **options)
        return response.json() if response.headers.get("content-type", "").startswith("application/json") else {"code": "0"}

    async def message(self, method: str, path: str, **options) -> str | None:
        return (await self.call(method, path, **options)).get("message")

    async def login(self, username: str, password: str) -> "Account":
        data = (await self.call("POST", "/auth/login", json={"username": username, "password": password})).get("data") or {}
        return Account(self.http, data.get("token", ""), data.get("userId", ""))


@pytest.fixture
async def http():
    async with httpx.AsyncClient(base_url=URL, timeout=30) as client:
        yield client


@pytest.fixture
async def admin(http):
    return await Account(http).login("admin", "admin")


@asynccontextmanager
async def database():
    async with await psycopg.AsyncConnection.connect(**load_settings().pg_params, autocommit=True) as db:
        yield db


async def create_user(admin: Account, password: str) -> tuple[str, str]:
    name = f"u{uuid.uuid4().hex[:10]}"
    created = await admin.call("POST", "/users", json={"username": name, "password": password, "role": "user"})
    return name, created["data"]


async def test_ordinary_users_only_reach_what_they_need(http, admin):
    name, id = await create_user(admin, "pass")
    user = await Account(http).login(name, "pass")
    async with database() as db:
        [document] = await (await db.execute("SELECT id FROM t_knowledge_document WHERE deleted = 0 LIMIT 1")).fetchone()
    paths = endpoints()
    assert len(paths) > 60 and OPEN <= set(paths)
    wrong = []
    for method, path in paths:
        if path.startswith("/auth/"):
            continue
        real = path.replace("{docId}", document) if (method, path) in OPEN else re.sub(r"{[^}]*}", "0", path)
        if path == "/agent/v1/chat":
            continue
        options = {"files": {"file": ("a.md", b"x")}} if path.endswith("/upload") else {} if method == "GET" else {"json": {}}
        denied = await user.message(method, real, **options) == "权限不足"
        allowed = (method, path) in OPEN or path.startswith("/agent/v1/")
        if denied == allowed:
            wrong.append((method, path, "不该拒绝" if denied else "应该拒绝"))
        if method == "GET" and await admin.message(method, real) == "权限不足":
            wrong.append((method, path, "管理员被拒绝"))
    assert wrong == []
    # 名单里的真能用，不只是没说“权限不足”
    for path in ("/user/me", "/sample-questions/random", f"/knowledge-base/docs/{document}", "/agent/v1/meta", "/agent/v1/conversations"):
        assert (await user.call("GET", path))["code"] == "0", path
    await admin.call("DELETE", f"/users/{id}")


async def test_password_changes_end_other_logins(http, admin):
    name, id = await create_user(admin, "first")
    phone, laptop = await Account(http).login(name, "first"), await Account(http).login(name, "first")
    assert await phone.message("PUT", "/user/password", json={"currentPassword": "错的", "newPassword": "second"}) == "当前密码不正确"
    assert (await phone.call("PUT", "/user/password", json={"currentPassword": "first", "newPassword": "second"}))["code"] == "0"
    # 自己改密码，当前这个登录留着，别处的失效
    assert (await phone.call("GET", "/user/me"))["code"] == "0"
    assert "未登录" in await laptop.message("GET", "/user/me")
    assert not (await Account(http).login(name, "first")).token
    # 管理员重置，全部失效；Python 查的是同一份登录态
    assert (await admin.call("PUT", f"/users/{id}", json={"password": "third"}))["code"] == "0"
    assert "未登录" in await phone.message("GET", "/user/me")
    async with Redis(**load_settings().redis_params) as redis:
        assert not await redis.exists(f"Authorization:login:token:{phone.token}")
    # 只改别的，不影响登录
    phone = await Account(http).login(name, "third")
    assert (await admin.call("PUT", f"/users/{id}", json={"avatar": "a.png"}))["code"] == "0"
    assert (await phone.call("GET", "/user/me"))["data"]["avatar"] == "a.png"
    await admin.call("DELETE", f"/users/{id}")
    assert "未登录" in await phone.message("GET", "/user/me")


async def test_users_deleted_behind_our_back_are_not_logged_in(http, admin):
    """旧版本删用户时没有清掉登录态。"""
    name, id = await create_user(admin, "pass")
    user = await Account(http).login(name, "pass")
    async with database() as db:
        await db.execute("UPDATE t_user SET deleted = 1 WHERE id = %s", (id,))
    for path in ("/user/me", "/agent/v1/conversations", "/users"):
        assert "未登录" in await user.message("GET", path)


async def test_passwords_are_stored_hashed(admin):
    name, _ = await create_user(admin, "看不到我")
    async with database() as db:
        rows = await (await db.execute("SELECT username, password FROM t_user")).fetchall()
    stored = dict(rows)
    # 启动时把原来的明文也转掉了
    assert "admin" in stored and name in stored
    assert [user for user, password in rows if not re.fullmatch(r"\$2a\$\d\d\$.{53}", password)] == []


async def test_cookies_are_not_a_login(http, admin):
    response = await http.post("/api/ragent/auth/login", json={"username": "admin", "password": "admin"})
    assert "set-cookie" not in response.headers
    token = response.json()["data"]["token"]
    async with httpx.AsyncClient(base_url=URL) as browser:
        response = await browser.get("/api/ragent/user/me", headers={"Cookie": f"Authorization={token}"})
        assert "未登录" in response.json()["message"]
