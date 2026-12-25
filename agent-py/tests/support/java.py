"""用管理员身份调 Java 接口，直接查库核对。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import psycopg

from ragent_agent.config import load_settings


class Java:
    def __init__(self, client: httpx.AsyncClient, db: psycopg.AsyncConnection):
        self.client = client
        self.db = db

    async def call(self, method: str, path: str, **options):
        """返回接口给的数据，接口报错就抛 AssertionError，内容是它给的原因。"""
        response = await self.client.request(method, "/api/ragent" + path, **options)
        if not response.content:  # 意图树的修改接口，成功时什么都不返回
            return None
        body = response.json()
        if body["code"] != "0":
            raise AssertionError(body["message"])
        return body.get("data")

    async def rows(self, sql: str, *args) -> list[tuple]:
        return await (await self.db.execute(sql, args)).fetchall()

    async def create_kb(self, name: str, collection: str, **options) -> str:
        model = load_settings().ai.embedding.default_model
        await self.call("POST", "/knowledge-base", json={"name": name, "collectionName": collection, "embeddingModel": model}, **options)
        [[id]] = await self.rows("SELECT id FROM t_knowledge_base WHERE collection_name = %s AND deleted = 0", collection)
        return id


@asynccontextmanager
async def connect(url: str) -> AsyncIterator[Java]:
    async with (
        httpx.AsyncClient(base_url=url, timeout=60) as client,
        await psycopg.AsyncConnection.connect(**load_settings().pg_params, autocommit=True) as db,
    ):
        java = Java(client, db)
        login = await java.call("POST", "/auth/login", json={"username": "admin", "password": "admin"})
        client.headers["Authorization"] = login["token"]
        yield java
