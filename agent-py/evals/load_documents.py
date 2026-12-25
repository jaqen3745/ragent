"""把 evals/documents 传进“集团知识库”，走正常的入库流程。已经有的跳过。

只在单独的评测库里用，别传进回归测试的库，否则检索样本会变。要先起好指向评测库的 Java 和入库服务：
    python -m evals.load_documents http://127.0.0.1:9195
"""

import asyncio
import sys
from pathlib import Path

import httpx
import psycopg

from ragent_agent.config import load_settings

DOCUMENTS = Path(__file__).parent / "documents"
COLLECTION = "group_kb"


async def main(url: str) -> None:
    async with (
        httpx.AsyncClient(base_url=f"{url}/api/ragent", timeout=60) as http,
        await psycopg.AsyncConnection.connect(**load_settings().pg_params, autocommit=True) as conn,
    ):
        async def call(method: str, path: str, **options):
            body = (await http.request(method, path, **options)).json()
            if body.get("code") != "0":
                raise SystemExit(f"{method} {path} 失败: {body}")
            return body.get("data")

        async def rows() -> dict[str, tuple[str, str, int]]:
            cursor = await conn.execute(
                "SELECT d.doc_name, d.id, d.status, d.chunk_count FROM t_knowledge_document d JOIN t_knowledge_base b"
                " ON b.id = d.kb_id WHERE b.collection_name = %s AND b.deleted = 0 AND d.deleted = 0", (COLLECTION,))
            return {row[0]: row[1:] for row in await cursor.fetchall()}

        http.headers["Authorization"] = (await call(
            "POST", "/auth/login", json={"username": "admin", "password": "admin"}))["token"]
        library = await (await conn.execute(
            "SELECT id FROM t_knowledge_base WHERE collection_name = %s AND deleted = 0", (COLLECTION,))).fetchone()
        if library is None:
            raise SystemExit(f"没有知识库 {COLLECTION}，先还原测试库快照")
        existing = await rows()
        names = [path for path in sorted(DOCUMENTS.glob("*.md")) if path.name not in existing]
        for path in names:
            await call("POST", f"/knowledge-base/{library[0]}/docs/upload",
                       files={"file": (path.name, path.read_bytes(), "text/markdown")},
                       data={"sourceType": "file", "processMode": "chunk"})
        existing = await rows()
        for path in names:
            await call("POST", f"/knowledge-base/docs/{existing[path.name][0]}/chunk")
        for _ in range(120):
            existing = await rows()
            if all(existing[path.name][1] in ("success", "failed") for path in names):
                break
            await asyncio.sleep(0.5)
        for name, (_, status, count) in sorted(existing.items()):
            print(status, count, name)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
