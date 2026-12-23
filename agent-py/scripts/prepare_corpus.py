"""给检索基线准备语料：用 Java 的真实入库流程建三个知识库，再写入意图节点和术语。

要求 infra.sh java 和 infra.sh seed 已经跑过。用法：python scripts/prepare_corpus.py
"""

import asyncio
import sys
from pathlib import Path

import httpx
import psycopg
from redis.asyncio import Redis

from ragent_agent.config import load_settings

HERE = Path(__file__).resolve().parent
DOCS = HERE.parents[1] / "resources/docs/knowledge"
BASE = "http://127.0.0.1:9090/api/ragent"
LIBRARIES = {
    "group_kb": ("集团知识库", "group"),
    "biz_oa_kb": ("OA系统文档", "biz/biz-oa"),
    "biz_ins_kb": ("互联网保险文档", "biz/biz-ins"),
}
CACHE_KEYS = ("ragent:intent:tree", "ragent:query-term:mappings", "ragent:agent:enabled-skills:v1",
              "ragent:agent:resolved-prompts:v2")


async def api(client: httpx.AsyncClient, method: str, path: str, **kwargs):
    body = (await client.request(method, BASE + path, **kwargs)).json()
    if body.get("code") != "0":
        sys.exit(f"{method} {path} 失败: {body}")
    return body.get("data")


async def main() -> None:
    settings = load_settings()
    async with (
        httpx.AsyncClient(timeout=120) as client,
        await psycopg.AsyncConnection.connect(**settings.pg_params, autocommit=True) as conn,
    ):
        async def one(sql: str, *args):
            row = await (await conn.execute(sql, args)).fetchone()
            return row and row[0]

        login = await api(client, "POST", "/auth/login", json={"username": "admin", "password": "admin"})
        client.headers["Authorization"] = login["token"]
        waiting = []
        for collection, (name, folder) in LIBRARIES.items():
            find_library = "SELECT id FROM t_knowledge_base WHERE collection_name = %s AND deleted = 0"
            library = await one(find_library, collection)
            if not library:
                await api(client, "POST", "/knowledge-base", json={
                    "name": name, "collectionName": collection,
                    "embeddingModel": settings.ai.embedding.default_model,
                })
                library = await one(find_library, collection)
            for path in sorted((DOCS / folder).rglob("*.md")):
                find_document = (
                    "SELECT id FROM t_knowledge_document WHERE kb_id = %s AND doc_name = %s AND deleted = 0"
                )
                if await one(find_document, library, path.name):
                    continue
                await api(client, "POST", f"/knowledge-base/{library}/docs/upload",
                          files={"file": (path.name, path.read_bytes(), "text/markdown")},
                          data={"sourceType": "file", "processMode": "chunk"})
                document = await one(find_document, library, path.name)
                await api(client, "POST", f"/knowledge-base/docs/{document}/chunk")
                waiting.append((path.name, document))
        for name, document in waiting:
            for _ in range(120):
                status = await one("SELECT status FROM t_knowledge_document WHERE id = %s", document)
                if status in ("success", "failed"):
                    break
                await asyncio.sleep(0.5)
            print(status, name, await one("SELECT chunk_count FROM t_knowledge_document WHERE id = %s", document))
        await conn.execute((HERE.parent / "tests/fixtures/intents.sql").read_text(encoding="utf-8"))
        redis = Redis(**settings.redis_params)
        await redis.delete(*CACHE_KEYS)
        await redis.aclose()
        rows = await (await conn.execute(
            "SELECT collection_name, count(*) FROM t_knowledge_vector GROUP BY 1 ORDER BY 1")).fetchall()
        print("分块数", dict(rows))


asyncio.run(main())
