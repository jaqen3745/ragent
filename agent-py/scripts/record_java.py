"""录制 Java 版的行为，作为 Python 的验收基线。

要求 infra.sh model --record、mcp、java、seed 和 prepare_corpus.py 都已就绪。

用法：python -m scripts.record_java 输出目录 [--skip-retrieval]
"""

import asyncio
import gzip
import json
import sys
from pathlib import Path

import httpx

from tests.support.client import AgentClient
from tests.support.normalize import normalize
from tests.support.scenarios import EXCLUSIVE, REGISTRY, Users
from tests.support.scripts import RETRIEVAL_QUESTIONS, SEARCH_PREFIX, scenario_for

JAVA = "http://127.0.0.1:9090"
MODEL = "http://127.0.0.1:18080"
# 单用户最多 5 个并发，留一个余量
PARALLEL = 4


def write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    if path.suffix == ".gz":
        path.write_bytes(gzip.compress(text.encode(), mtime=0))
    else:
        path.write_text(text, encoding="utf-8")


async def login(username: str) -> str:
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{JAVA}/api/ragent/auth/login", json={"username": username, "password": username}
        )
        return response.json()["data"]["token"]


async def take_requests() -> list[dict]:
    async with httpx.AsyncClient() as client:
        return (await client.get(f"{MODEL}/_requests")).json()


async def record_retrieval(client: AgentClient, out: Path) -> None:
    """逐个问，好把模型请求对上问题。"""
    await take_requests()
    records, sent = [], {}
    for question in RETRIEVAL_QUESTIONS:
        evaluated = (await client.call("GET", "/rag/eval", params={"question": question})).json["data"]
        evaluated.pop("latencyMs")
        await take_requests()
        reply = await client.chat(SEARCH_PREFIX + question)
        tool = next(d for name, d in reply.events if name == "block" and d.get("result") is not None)
        requests = [r for r in await take_requests() if r["kind"] in ("llm", "embedding", "rerank")]
        # 子问题并行，请求先后不固定
        requests.sort(key=lambda r: json.dumps(r, sort_keys=True, ensure_ascii=False))
        records.append({"question": question, "eval": evaluated, "result": tool["result"]})
        sent[question] = requests
    write(out / "retrieval.json", records)
    write(out / "retrieval_requests.json.gz", sent)


async def record_scenarios(users: Users, out: Path) -> None:
    slots = asyncio.Semaphore(PARALLEL)

    async def run(name: str) -> None:
        async with slots:
            try:
                record = await REGISTRY[name](users)
            except Exception as e:
                print(f"场景 {name} 出错: {type(e).__name__}: {e}")
                raise
            write(out / "scenarios" / f"{name}.json", normalize(record))

    await take_requests()
    await asyncio.gather(*(run(name) for name in REGISTRY if name not in EXCLUSIVE))
    for name in EXCLUSIVE:
        await run(name)

    # 主对话请求只留作参考：两个框架拼消息的方式不同，不逐字比对
    grouped: dict[str, list] = {}
    for request in await take_requests():
        if request["kind"] == "main":
            asked = [m["content"] for m in request["body"]["messages"]
                     if m["role"] == "user" and isinstance(m["content"], str) and scenario_for(m["content"])]
            grouped.setdefault(asked[-1], []).append(request["body"])
    write(out / "main_requests.json.gz", grouped)


async def main() -> None:
    out = Path(sys.argv[1])
    users = Users(JAVA, await login("admin"), await login("tester"))
    try:
        if "--skip-retrieval" not in sys.argv:
            await record_retrieval(users.me, out)
        await record_scenarios(users, out)
    finally:
        await users.close()


asyncio.run(main())
