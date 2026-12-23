"""停机时在途的对话要落库、放锁。用镜像跑，参数是镜像名。

用法：python -m scripts.check_shutdown ragent-agent:test
"""

import asyncio
import os
import subprocess
import sys
import time

import httpx
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from ragent_agent.main import app
from tests.contract.test_parity import MODEL_URL, TESTER, login
from tests.support.client import AgentClient
from tests.support.scenarios import start_long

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
        client = AgentClient(URL, await login(redis, TESTER))
        running, conversation, _ = await start_long(client)
        begin = time.monotonic()
        await asyncio.to_thread(podman, "stop", "-t", "40", NAME)
        cost = time.monotonic() - begin
        await asyncio.gather(running, return_exceptions=True)
        locks = [key async for key in redis.scan_iter(f"ragent:agent:run-*:{TESTER}*")]
    # 容器已经停了，借本进程直接查库
    async with app.router.lifespan_context(app):
        messages = await app.state.services.store.list_messages(conversation, TESTER)
    code = podman("inspect", "-f", "{{.State.ExitCode}}", NAME).strip()
    podman("rm", NAME)
    last = messages[-1]
    print(f"停机用时 {cost:.1f}s, 退出码 {code}, 残留锁 {len(locks)}, 最后一条 {last['role']} {last['messageStatus']}"
          f" {len(last['content'])} 字")
    ok = cost < 10 and not locks and last["messageStatus"] == "INTERRUPTED" and last["content"]
    sys.exit(0 if ok else "停机收尾不对")


asyncio.run(main())
