"""停机时在途的对话要落库。用镜像跑，参数是镜像名。锁在 Java 那边，这里不管。

用法：python -m scripts.check_shutdown ragent-agent:test
"""

import asyncio
import os
import subprocess
import sys
import time

import httpx
import psycopg
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.contract.test_scenarios import MODEL_URL, TESTER, login
from tests.support.scripts import SCENARIOS

NAME, URL = "ragent-py-shutdown", "http://127.0.0.1:9096"


def podman(*args: str) -> str:
    return subprocess.run(["podman", *args], capture_output=True, text=True, check=True).stdout


async def main() -> None:
    subprocess.run(["podman", "rm", "-f", NAME], capture_output=True, check=False)
    keep = [k for k in os.environ if k.startswith(("RAGENT_", "SPRING_"))]
    # 宽限期改成 1 秒，好让长回答一定赶不上
    podman("run", "-d", "--name", NAME, "--network", "host", *(f"--env={key}" for key in keep),
           f"--env=AI_PROVIDERS_BAILIAN_URL={MODEL_URL}", "--env=BAILIAN_API_KEY=stub", sys.argv[1],
           "uvicorn", "ragent_agent.main:app", "--port", "9096", "--timeout-graceful-shutdown", "1")
    async with httpx.AsyncClient() as http, Redis(**load_settings().redis_params) as redis:
        for _ in range(60):
            try:
                if (await http.get(f"{URL}/healthz")).status_code == 200:
                    break
            except httpx.TransportError:
                await asyncio.sleep(0.5)
        conversation = str(time.time_ns())
        command = {"taskId": conversation, "conversationId": conversation, "created": True,
                   "question": SCENARIOS["stop_text"].question}
        headers = {"Authorization": await login(redis, TESTER)}
        answering = asyncio.Event()

        async def read() -> None:
            async with http.stream("POST", f"{URL}/agent/v1/chat", json=command, headers=headers) as response:
                async for line in response.aiter_lines():
                    if '"type":"answer"' in line:
                        answering.set()

        reading = asyncio.create_task(read())
        await asyncio.wait_for(answering.wait(), 30)
        begin = time.monotonic()
        await asyncio.to_thread(podman, "stop", "-t", "40", NAME)
        cost = time.monotonic() - begin
        await asyncio.gather(reading, return_exceptions=True)
    async with await psycopg.AsyncConnection.connect(**load_settings().pg_params) as conn:
        cursor = await conn.execute("SELECT role, message_status, content FROM t_agent_message"
                                    " WHERE conversation_id = %s ORDER BY id DESC LIMIT 1", (conversation,))
        role, status, content = await cursor.fetchone()
    code = podman("inspect", "-f", "{{.State.ExitCode}}", NAME).strip()
    podman("rm", NAME)
    print(f"停机用时 {cost:.1f}s, 退出码 {code}, 最后一条 {role} {status} {len(content)} 字")
    ok = cost < 10 and status == "INTERRUPTED" and content
    sys.exit(0 if ok else "停机收尾不对")


asyncio.run(main())
