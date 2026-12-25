"""目标和进展会不会丢：反问后回答、进程被杀、模型不稳定，各跑几个会话，看最后有没有答对。

在评测库上跑，题目用 evals/generate.py 出的。Python 服务要用 --serve 起，它会让模型请求随机断线：
    python -m scripts.recovery_check --serve 9095 [断线概率]
    scripts/infra.sh java 9195 9095
    python -m scripts.recovery_check http://127.0.0.1:9195 cases.jsonl clarify,crash,flaky
"""

import asyncio
import os
import random
import re
import subprocess
import sys
from pathlib import Path

import httpx
import httpx2
import uvicorn

from ragent_agent.evaluation.cases import Case, load_cases
from ragent_agent.evaluation.grade import is_correct
from tests.support.client import AgentClient

UNIT, PORT = "ragent-py-agent-9095", 9095
TIMES = 10


# ---------------------------------------------------------------- 不稳定的服务
class Flaky(httpx2.AsyncBaseTransport):
    """一部分流式回复说到一半就断。"""

    def __init__(self, inner: httpx2.AsyncBaseTransport, chance: float):
        self._inner, self._chance = inner, chance

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await self._inner.handle_async_request(request)
        if b'"stream":true' in request.content.replace(b" ", b"") and random.random() < self._chance:
            response.stream = _Cut(response.stream)
        return response


class _Cut(httpx2.AsyncByteStream):
    def __init__(self, inner: httpx2.AsyncByteStream):
        self._inner = inner

    async def __aiter__(self):
        async for piece in self._inner:
            yield piece
            print("评测故意断线", flush=True)
            raise httpx2.ReadError("评测故意断线")

    async def aclose(self) -> None:
        await self._inner.aclose()


def serve(port: int, chance: float) -> None:
    from ragent_agent.agent import factory
    from ragent_agent.main import app

    original = factory.AgentFactory.__init__

    def patched(self, *args, **kwargs):
        original(self, *args, **kwargs)
        http = self.model.client._client
        http._transport = Flaky(http._transport, chance)
        http._mounts = {}

    factory.AgentFactory.__init__ = patched
    uvicorn.run(app, host="127.0.0.1", port=port)


# ---------------------------------------------------------------- 会话
class Talk:
    def __init__(self, client: AgentClient, case: Case):
        self.client, self.case, self.id, self.text = client, case, None, ""
        self.tools = 0

    async def say(self, text: str, enough: asyncio.Event | None = None, count: list[int] | None = None) -> None:
        """enough 和 count 用来等所有会话都查过几次资料。"""
        async def watch(event) -> None:
            name, data = event
            if name == "meta":
                self.id = data["conversationId"]
            elif name == "block" and data.get("status") == "done":
                self.tools += 1
                if self.tools == 2 and count and enough:
                    count[0] -= 1
                    if count[0] <= 0:
                        enough.set()

        try:
            reply = await self.client.chat(text, self.id, watch)
        except httpx.HTTPError as e:
            self.text = f"连接断了：{type(e).__name__}"
            return
        if reply.json:
            self.text = str(reply.json)
            return
        self.text = "".join(d["delta"] for n, d in reply.events if n == "message" and d["type"] == "answer")

    @property
    def right(self) -> bool:
        return is_correct(self.case.expect, self.text)


async def clarify(talks: list[Talk]) -> None:
    """先不说去哪，等它反问再补一个地名。"""
    async def one(talk: Talk) -> None:
        city = re.search(r"去(.+?)出差", talk.case.question)[1]
        await talk.say(talk.case.question.replace(f"去{city}出差", "出差") + "如果还缺什么信息，直接问我。")
        await talk.say(city)

    await asyncio.gather(*(one(talk) for talk in talks))


async def crash(talks: list[Talk]) -> None:
    """都查过两次资料之后，把 Python 服务直接杀掉，再起来，说继续。"""
    enough, count = asyncio.Event(), [len(talks) - 2]
    asking = asyncio.gather(*(talk.say(talk.case.question, enough, count) for talk in talks))
    await asyncio.wait_for(enough.wait(), 100)
    subprocess.run(["systemctl", "kill", "-s", "KILL", UNIT], check=True)
    await asking
    early = [talk for talk in talks if talk.right]
    print(f"杀进程前已经答完的 {len(early)} 个")
    subprocess.run(["bash", os.environ["RECOVERY_RESTART"]], check=True, stdout=subprocess.DEVNULL)
    # 连接断开后，Java 过 5 秒才放开会话锁
    await asyncio.sleep(5)
    await asyncio.gather(*(talk.say("继续") for talk in talks if talk not in early))


async def flaky(talks: list[Talk]) -> None:
    await asyncio.gather(*(talk.say(talk.case.question) for talk in talks))


GROUPS = {"clarify": (clarify, ("a3",)), "crash": (crash, ("a6", "a8", "b7")), "flaky": (flaky, ("a4", "b5", "a6"))}


async def main(url: str, path: str, names: str) -> None:
    from scripts.live_check import Database, new_client, new_user

    cases, db = load_cases(Path(path)), Database()
    for name in names.split(","):
        run, wanted = GROUPS[name]
        chosen = [case for case in cases if case.id.startswith(wanted)]
        talks = []
        for n in range(TIMES):
            talks.append(Talk(await new_client(url, await new_user(db)), chosen[n % len(chosen)]))
        await run(talks)
        print(f"== {name}：{sum(talk.right for talk in talks)}/{len(talks)}", flush=True)
        for talk in talks:
            if not talk.right:
                print("  没答对", talk.case.id, talk.case.expect.says, talk.id, talk.text[:260].replace("\n", " "))
        await asyncio.gather(*(talk.client.close() for talk in talks))


if __name__ == "__main__":
    if sys.argv[1] == "--serve":
        serve(int(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 0.0)
    else:
        asyncio.run(main(*sys.argv[1:]))
