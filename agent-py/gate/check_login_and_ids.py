"""第 0 步：核对登录态和雪花 ID。先跑 JavaProbe，再用 Python 读同一个 Redis。

用法：python gate/check_login_and_ids.py 类路径文件
"""

import asyncio
import itertools
import subprocess
import sys
import time
from pathlib import Path

from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from ragent_agent.auth import NotLoggedIn, load_user
from ragent_agent.config import load_settings
from ragent_agent.ids import Snowflake, create_snowflake

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ADMIN = "2001523723396308993"

failures = []


def check(name, ok, detail=""):
    print(("通过" if ok else "失败"), name, detail)
    if not ok:
        failures.append(name)


def run_java(classpath: str) -> dict[str, str]:
    lua = REPO / "framework/src/main/resources/lua/snowflake_init.lua"
    redis = load_settings().redis_params
    out = subprocess.run(
        ["java", "-Xmx128m", "-cp", classpath, str(HERE / "JavaProbe.java"), str(redis["port"]), redis["password"], str(lua), ADMIN],
        check=False, capture_output=True, text=True, timeout=90,
    )
    if out.returncode:
        sys.exit(out.stderr[-3000:])
    return dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line and " " not in line.split("=")[0])


async def rejected(redis, pool, token) -> bool:
    try:
        await load_user(redis, pool, token)
        return False
    except NotLoggedIn:
        return True


async def main():
    java = await asyncio.to_thread(run_java, Path(sys.argv[1]).read_text().strip())
    redis = Redis(**load_settings().redis_params)
    async with AsyncConnectionPool(kwargs=load_settings().pg_params, min_size=1, max_size=2, open=False) as pool:
        valid = java["valid"]
        user = await load_user(redis, pool, valid)
        check("有效登录", (user.user_id, user.username, user.role) == (ADMIN, "admin", "admin"))
        ttl = await redis.ttl(f"Authorization:login:token:{valid}")
        check("有效期沿用 30 天", 2592000 - 120 < ttl <= 2592000, f"剩余 {ttl}s")
        kicked_raw = await redis.get(f"Authorization:login:token:{java['kicked']}")
        check("被踢下线", await rejected(redis, pool, java["kicked"]), f"Redis 值 {kicked_raw}")
        check("已退出", await rejected(redis, pool, java["loggedOut"]))
        check("用户已不存在", await rejected(redis, pool, java["unknownUser"]))
        for token in (None, "", "  ", "0" * 32):
            check(f"无效 token {token!r}", await rejected(redis, pool, token))
        await redis.pexpire(f"Authorization:login:token:{valid}", 50)
        await asyncio.sleep(0.2)
        check("登录过期", await rejected(redis, pool, valid))

    java_id, java_worker, java_dc, java_time = java["snowflake"].split(",")
    value = int(java_id)
    check("位布局", (value >> 12 & 31, value >> 17 & 31) == (int(java_worker), int(java_dc)))
    check("起始时间", (value >> 22) + 1288834974657 == int(java_time))
    same = Snowflake(int(java_worker), int(java_dc), clock=lambda: int(java_time)).next_id()
    check("同机器号同时刻算出同一个 ID", int(same) == value & ~0xFFF, same)

    first, second = await create_snowflake(redis), await create_snowflake(redis)
    machines = {(int(java_worker), int(java_dc)), *((s.worker_id, s.datacenter_id) for s in (first, second))}
    check("机器号互不重复", len(machines) == 3, str(sorted(machines)))
    begin = time.perf_counter()
    ids = [int(first.next_id()) for _ in range(50_000)]
    check("递增且不重复", all(a < b for a, b in itertools.pairwise(ids)), f"5 万个 {time.perf_counter() - begin:.2f}s")
    check("排在 Java 先生成的 ID 之后", ids[0] > value)
    await redis.aclose()
    sys.exit(f"未通过: {failures}" if failures else 0)


asyncio.run(main())
