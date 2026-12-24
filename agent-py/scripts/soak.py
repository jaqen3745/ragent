"""并发压测，看锁、连接、内存有没有泄漏。主模型是假的，瓶颈和泄漏都在服务自己身上。

请求打 Java 的 9090，由它转给 9091 的 Python。用法：python -m scripts.soak 秒数 [并发数]
"""

import asyncio
import random
import subprocess
import sys
import time
from collections import Counter

import httpx
import psycopg
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.contract.test_scenarios import login
from tests.support.client import AgentClient
from tests.support.scenarios import start_long
from tests.support.scripts import SCENARIOS

JAVA, PYTHON = 9090, 9091
SECONDS, WORKERS = int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 20


async def converse(client: AgentClient) -> str:
    """随机走一种场景，返回结局。结局不对就是出错。"""
    kind = random.choice(["plain", "plain", "search", "parallel", "approve", "deny", "stop", "leave", "error"])
    if kind == "stop":
        running, _, task_id = await start_long(client)
        await client.stop(task_id)
        reply = await running
        return "stop" if reply.first("cancel") else "stop 没有生效"
    if kind == "leave":
        async def leave(event) -> bool:
            return event[0] == "message"

        await client.chat(SCENARIOS["stop_text"].question, on_event=leave)
        return "leave"
    name = "model_error" if kind == "error" else kind
    reply = await client.chat(SCENARIOS[name].question)
    if reply.json:
        return f"{kind} 被拒: {reply.json['message']}"
    if card := reply.first("confirm"):
        reply = await client.confirm(reply.first("meta")["conversationId"], card["messageId"], kind == "approve")
    expected = "INTERRUPTED" if kind == "error" else "NORMAL"
    status = (reply.first("finish") or {}).get("messageStatus")
    return kind if status == expected and reply.events[-1][0] == "done" else f"{kind} 结局不对: {status}"


def process(unit: str) -> dict:
    pid = subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", f"ragent-py-{unit}"],
                         capture_output=True, text=True, check=True).stdout.strip()
    with open(f"/proc/{pid}/status", encoding="utf-8") as f:
        status = dict(line.split(":", 1) for line in f)
    files = subprocess.run(["ls", f"/proc/{pid}/fd"], capture_output=True, text=True, check=True).stdout.count("\n")
    return {"内存MB": int(status["VmRSS"].split()[0]) // 1024, "线程": int(status["Threads"]), "文件句柄": files}


async def snapshot(redis: Redis, params: dict) -> dict:
    async with await psycopg.AsyncConnection.connect(**params) as conn:
        row = await (await conn.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = 'ragent'")).fetchone()
    locks = [key async for key in redis.scan_iter("ragent:agent:*", count=1000) if b"-lock:" in key or b"-permit:" in key]
    tasks = [key async for key in redis.scan_iter("ragent:agent-py:*", count=1000)]
    async with httpx.AsyncClient() as http:
        running = (await http.get(f"http://127.0.0.1:{PYTHON}/healthz")).json()["running"]
    return {"Java": process(f"java-{JAVA}"), "Python": process(f"agent-{PYTHON}"), "PG连接": row[0] - 1,
            "锁": len(locks), "任务键": len(tasks), "运行中": running}


async def main() -> None:
    settings = load_settings()
    redis = Redis(**settings.redis_params)
    users = [f"8{i:018d}" for i in range(WORKERS)]
    async with await psycopg.AsyncConnection.connect(**settings.pg_params, autocommit=True) as conn:
        for user in users:
            await conn.execute("INSERT INTO t_user (id, username, password, role) VALUES (%s, %s, '-', 'user')"
                               " ON CONFLICT DO NOTHING", (user, f"soak-{user}"))
    clients = [AgentClient(f"http://127.0.0.1:{JAVA}", await login(redis, user)) for user in users]
    outcomes: Counter = Counter()
    deadline = time.monotonic() + SECONDS

    async def work(client: AgentClient) -> None:
        while time.monotonic() < deadline:
            try:
                outcomes[await converse(client)] += 1
            except Exception as e:  # noqa: BLE001
                outcomes[f"异常 {type(e).__name__}"] += 1

    begin = await snapshot(redis, settings.pg_params)
    print("开始", begin, flush=True)
    working = asyncio.gather(*(work(client) for client in clients))
    for _ in range(4):
        await asyncio.sleep(SECONDS / 4)
        print("进行中", sum(outcomes.values()), await snapshot(redis, settings.pg_params), flush=True)
    await working
    await asyncio.sleep(5)
    end = await snapshot(redis, settings.pg_params)
    print("结束", end)
    print("次数", dict(outcomes.most_common()))
    await asyncio.gather(*(client.close() for client in clients), redis.aclose())
    bad = [name for name in outcomes if " " in name]
    leaked = {key: end[key] for key in ("锁", "任务键", "运行中") if end[key] > begin[key]}
    sys.exit(f"异常结局: {bad} 残留: {leaked}" if bad or leaked else 0)


asyncio.run(main())
