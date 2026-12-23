"""跑一个场景并打印和 Java 基线的差异。用法：python -m tests.support.show_diff 场景..."""

import asyncio
import difflib
import json
import os
import sys

from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.contract.test_parity import ADMIN, FIXTURES, TESTER, comparable, login
from tests.support.normalize import normalize
from tests.support.scenarios import REGISTRY, Users


async def main() -> None:
    redis = Redis(**load_settings().redis_params)
    url = os.environ.get("RAGENT_AGENT_URL", "http://127.0.0.1:9090")
    users = Users(url, await login(redis, ADMIN), await login(redis, TESTER))
    for name in sys.argv[1:]:
        actual = comparable(json.loads(json.dumps(normalize(await REGISTRY[name](users)))))
        expected = comparable(json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8")))
        texts = [json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True).splitlines() for d in (expected, actual)]
        print(f"==== {name}")
        print("\n".join(line[:200] for line in difflib.unified_diff(*texts, "java", "python", lineterm="", n=2)))
    await users.close()
    await redis.aclose()


asyncio.run(main())
