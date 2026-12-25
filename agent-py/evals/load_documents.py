"""把一个或几个文件夹里的文档传进知识库，走正常的入库流程。已经有的跳过，知识库没有就建。

只在单独的评测库里用，别传进回归测试的库，否则检索样本会变。要先起好指向评测库的 Java 和入库服务：
    python -m evals.load_documents http://127.0.0.1:9195 group_kb=evals/documents
"""

import asyncio
import sys
from pathlib import Path

import httpx
import psycopg

from ragent_agent.config import load_settings

_WAIT_SECONDS = 500


async def load(http: httpx.AsyncClient, conn: psycopg.AsyncConnection, collection: str, folder: Path) -> None:
    async def call(method: str, path: str, **options):
        body = (await http.request(method, path, **options)).json()
        if body.get("code") != "0":
            raise SystemExit(f"{method} {path} 失败: {body}")
        return body.get("data")

    async def library() -> str | None:
        row = await (await conn.execute(
            "SELECT id FROM t_knowledge_base WHERE collection_name = %s AND deleted = 0", (collection,))).fetchone()
        return row and row[0]

    async def rows() -> dict[str, tuple[str, str, int]]:
        cursor = await conn.execute(
            "SELECT doc_name, id, status, chunk_count FROM t_knowledge_document WHERE kb_id = %s AND deleted = 0",
            (await library(),))
        return {row[0]: row[1:] for row in await cursor.fetchall()}

    if await library() is None:
        await call("POST", "/knowledge-base", json={
            "name": collection, "collectionName": collection, "embeddingModel": load_settings().ai.embedding.default_model})
    target, existing = await library(), await rows()
    names = [path for path in sorted(folder.glob("*.md")) if path.name not in existing]
    gate = asyncio.Semaphore(8)

    async def upload(path: Path) -> None:
        async with gate:
            await call("POST", f"/knowledge-base/{target}/docs/upload",
                       files={"file": (path.name, path.read_bytes(), "text/markdown")},
                       data={"sourceType": "file", "processMode": "chunk"})

    await asyncio.gather(*(upload(path) for path in names))
    existing = await rows()

    async def chunk(path: Path) -> None:
        async with gate:
            await call("POST", f"/knowledge-base/docs/{existing[path.name][0]}/chunk")

    await asyncio.gather(*(chunk(path) for path in names))
    for _ in range(_WAIT_SECONDS):
        existing = await rows()
        if all(existing[path.name][1] in ("success", "failed") for path in names):
            break
        await asyncio.sleep(1)
    failed = [name for name, (_, status, count) in existing.items() if status != "success" or not count]
    print(f"{collection}：{len(existing)} 份文档，{sum(count or 0 for _, _, count in existing.values())} 段", "没成功的", failed)


async def main(url: str, *targets: str) -> None:
    async with (
        httpx.AsyncClient(base_url=f"{url}/api/ragent", timeout=120) as http,
        await psycopg.AsyncConnection.connect(**load_settings().pg_params, autocommit=True) as conn,
    ):
        login = (await http.post("/auth/login", json={"username": "admin", "password": "admin"})).json()
        http.headers["Authorization"] = login["data"]["token"]
        for target in targets:
            collection, _, folder = target.partition("=")
            await load(http, conn, collection, Path(folder))


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
