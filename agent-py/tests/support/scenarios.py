"""契约场景。每个场景返回一份可序列化的记录：发了什么、收到什么、库里留下什么。

结果录在 fixtures/scenarios，每次跑完逐条比对。
"""

import asyncio
import inspect
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from tests.support.client import AgentClient, Reply, settled_messages
from tests.support.scripts import GUARD_BLOCKED, GUARD_BROKEN, SCENARIOS

Record = dict[str, Any]
REGISTRY: dict[str, Callable[..., Awaitable[Record]]] = {}


class Users:
    """me 是主用户，other 是另一个登录用户，anonymous 没有登录。"""

    def __init__(self, base_url: str, me: str, other: str):
        self.me = AgentClient(base_url, me)
        self.other = AgentClient(base_url, other)
        self.anonymous = AgentClient(base_url, None)

    async def close(self) -> None:
        await asyncio.gather(self.me.close(), self.other.close(), self.anonymous.close())


def scenario(func):
    REGISTRY[func.__name__] = func
    return func


def view(reply: Reply) -> Record:
    out: Record = {"status": reply.status, "contentType": reply.content_type}
    if reply.json is not None:
        return out | {"json": reply.json}
    return out | {"events": [list(event) for event in reply.events]}


def conversation_of(reply: Reply) -> str:
    return reply.first("meta")["conversationId"]


def ask(name: str):
    """只问一句的场景。"""

    async def run(users: Users) -> Record:
        reply = await users.me.chat(SCENARIOS[name].question)
        return {"chat": view(reply), "messages": await users.me.messages(conversation_of(reply))}

    REGISTRY[name] = run


for simple in ("plain", "search", "parallel", "max_iters", "unknown_tool", "masked_tool", "load_skill",
               "model_error", "stream_cut", "cut_once", "multi_step", "skip_check", "stall"):
    ask(simple)


def decide(name: str, approved: bool):
    """弹出确认卡片后同意或拒绝。"""

    async def run(users: Users) -> Record:
        asked = await users.me.chat(SCENARIOS[name].question)
        conversation = conversation_of(asked)
        waiting = await users.me.messages(conversation)
        decided = await users.me.confirm(conversation, asked.first("confirm")["messageId"], approved)
        return {
            "chat": view(asked),
            "waiting": waiting,
            "confirm": view(decided),
            "messages": await users.me.messages(conversation),
        }

    REGISTRY[name] = run


decide("approve", True)
decide("deny", False)
decide("mixed_approve", True)
decide("mixed_deny", False)


@scenario
async def confirm_rejections(users: Users) -> Record:
    asked = await users.me.chat(SCENARIOS["approve"].question)
    conversation, message = conversation_of(asked), asked.first("confirm")["messageId"]
    out = {
        "ask_while_waiting": view(await users.me.chat(SCENARIOS["plain"].question, conversation)),
        "by_other_user": view(await users.other.confirm(conversation, message, True)),
        "missing_message": view(await users.me.confirm(conversation, None, True)),
        "wrong_message": view(await users.me.confirm(conversation, "1", True)),
        "denied": view(await users.me.confirm(conversation, message, False)),
        "again": view(await users.me.confirm(conversation, message, True)),
    }
    return out | {"messages": await users.me.messages(conversation)}


@scenario
async def follow_up(users: Users) -> Record:
    first = await users.me.chat(SCENARIOS["search"].question)
    conversation = conversation_of(first)
    second = await users.me.chat(SCENARIOS["plain"].question, conversation)
    return {"second": view(second), "messages": await users.me.messages(conversation)}


def stopper(client: AgentClient, when: Callable[[str, Any], bool], out: Record):
    """满足条件时调一次停止接口，然后继续收流直到结束。"""
    task: list[str] = []

    async def on_event(event) -> None:
        name, data = event
        if name == "meta":
            task.append(data["taskId"])
        elif task and when(name, data):
            out["stop"] = view(await client.stop(task.pop()))

    return on_event


@scenario
async def stop_text(users: Users) -> Record:
    out: Record = {}
    on_event = stopper(users.me, lambda name, data: name == "message" and data["delta"] == "第5句。", out)
    reply = await users.me.chat(SCENARIOS["stop_text"].question, on_event=on_event)
    conversation = conversation_of(reply)
    after = await users.me.chat(SCENARIOS["plain"].question, conversation)
    return out | {"chat": view(reply), "after": view(after), "messages": await users.me.messages(conversation)}


@scenario
async def stop_thinking(users: Users) -> Record:
    out: Record = {}
    on_event = stopper(users.me, lambda name, data: name == "message" and data["delta"] == "第5句。", out)
    reply = await users.me.chat(SCENARIOS["stop_thinking"].question, on_event=on_event)
    conversation = conversation_of(reply)
    after = await users.me.chat(SCENARIOS["plain"].question, conversation)
    return out | {"chat": view(reply), "after": view(after), "messages": await users.me.messages(conversation)}


@scenario
async def resume(users: Users) -> Record:
    """做到一半停下来，再说继续，接的是原来的任务。"""
    out: Record = {}
    on_event = stopper(users.me, lambda name, data: name == "block" and data.get("name") == "plan_task" and data.get("ok"), out)
    reply = await users.me.chat(SCENARIOS["resume"].question, on_event=on_event)
    conversation = conversation_of(reply)
    after = await users.me.chat(SCENARIOS["go_on"].question, conversation)
    return out | {"chat": view(reply), "after": view(after), "messages": await users.me.messages(conversation)}


@scenario
async def ask_back(users: Users) -> Record:
    """反问之后用户只答了两个字，模型看得到原来的问题。"""
    first = await users.me.chat(SCENARIOS["ask_back"].question)
    conversation = conversation_of(first)
    second = await users.me.chat(SCENARIOS["answer_back"].question, conversation)
    return {"second": view(second), "messages": await users.me.messages(conversation)}


@scenario
async def stop_tool(users: Users) -> Record:
    out: Record = {}
    on_event = stopper(users.me, lambda name, data: name == "block" and data.get("status") == "running", out)
    reply = await users.me.chat(SCENARIOS["stop_tool"].question, on_event=on_event)
    conversation = conversation_of(reply)
    after = await users.me.chat(SCENARIOS["plain"].question, conversation)
    return out | {"chat": view(reply), "after": view(after), "messages": await users.me.messages(conversation)}


@scenario
async def disconnect(users: Users) -> Record:
    """用户关掉页面，服务端要停下来并保存已经输出的内容。"""

    async def leave(event) -> bool:
        return event[0] == "message" and event[1]["delta"] == "第5句。"

    reply = await users.me.chat(SCENARIOS["stop_text"].question, on_event=leave)
    return {"messages": await settled_messages(users.me, conversation_of(reply), 2)}


async def start_long(client: AgentClient) -> tuple[asyncio.Task, str, str]:
    """起一个长回答，等它开始输出后返回 (流任务, 会话 ID, 任务 ID)。"""
    meta: dict = {}
    streaming = asyncio.Event()

    async def on_event(event) -> None:
        if event[0] == "meta":
            meta.update(event[1])
        elif event[0] == "message":
            streaming.set()

    task = asyncio.create_task(client.chat(SCENARIOS["stop_text"].question, on_event=on_event))
    await asyncio.wait_for(streaming.wait(), 30)
    return task, meta["conversationId"], meta["taskId"]


@scenario
async def busy(users: Users) -> Record:
    """同一会话正在回答时，再提问、确认、删除都要拒绝；别人停不掉。"""
    running, conversation, task_id = await start_long(users.me)
    out = {
        "ask": view(await users.me.chat(SCENARIOS["plain"].question, conversation)),
        "confirm": view(await users.me.confirm(conversation, "1", True)),
        "delete": view(await users.me.call("DELETE", f"/agent/v1/conversations/{conversation}")),
        "stop_by_other": view(await users.other.stop(task_id)),
    }
    await asyncio.sleep(0.5)
    out["still_running"] = not running.done()
    out["stop"] = view(await users.me.stop(task_id))
    await running
    return out


@scenario
async def quota(users: Users) -> Record:
    started = await asyncio.gather(*(start_long(users.me) for _ in range(5)))
    out = {
        "sixth": view(await users.me.chat(SCENARIOS["plain"].question)),
        "other_user": view(await users.other.chat(SCENARIOS["plain"].question)),
    }
    await asyncio.gather(*(users.me.stop(task_id) for _, _, task_id in started))
    await asyncio.gather(*(task for task, _, _ in started))
    out["after_release"] = view(await users.me.chat(SCENARIOS["plain"].question))
    return out


@scenario
async def guard(users: Users) -> Record:
    conversation = conversation_of(await users.me.chat(SCENARIOS["plain"].question))
    out = {
        "blocked": view(await users.me.chat(GUARD_BLOCKED, conversation)),
        "broken": view(await users.me.chat(GUARD_BROKEN, conversation)),
    }
    return out | {"messages": await users.me.messages(conversation)}


@scenario
async def bad_requests(users: Users) -> Record:
    me = users.me
    return {
        "anonymous_chat": view(await users.anonymous.chat("你好")),
        "anonymous_list": view(await users.anonymous.call("GET", "/agent/v1/conversations")),
        "blank": view(await me.chat("  ")),
        "too_long": view(await me.chat("长" * 501)),
        "missing_question": view(await me.stream("GET", "/agent/v1/chat")),
        "unknown_conversation": view(await me.chat("你好", "123")),
        "stop_unknown_task": view(await me.stop("123")),
    }


@scenario
async def conversations(users: Users) -> Record:
    me, other = users.me, users.other
    ids = [conversation_of(await other.chat(SCENARIOS["plain"].question)) for _ in range(3)]
    path = f"/agent/v1/conversations/{ids[0]}"
    listing = (await other.call("GET", "/agent/v1/conversations")).json["data"]
    out: Record = {
        "meta": view(await other.call("GET", "/agent/v1/meta")),
        "list": [item for item in listing if item["conversationId"] in ids],
        "newest_first": [item["conversationId"] for item in listing if item["conversationId"] in ids] == ids[::-1],
        "rename": view(await other.call("PUT", f"{path}/title", json={"title": "  新标题  "})),
        "rename_long": view(await other.call("PUT", f"{path}/title", json={"title": "长" * 200})),
        "rename_blank": view(await other.call("PUT", f"{path}/title", json={"title": "  "})),
        "rename_by_stranger": view(await me.call("PUT", f"{path}/title", json={"title": "x"})),
        "messages_by_stranger": view(await me.call("GET", f"{path}/messages")),
        "delete_by_stranger": view(await me.call("DELETE", path)),
        "still_there": len(await other.messages(ids[0])),
        "delete": view(await other.call("DELETE", path)),
        "messages_after_delete": view(await other.call("GET", f"{path}/messages")),
        "ask_deleted": view(await other.chat(SCENARIOS["plain"].question, ids[0])),
        "batch_delete": view(await other.call("POST", "/agent/v1/conversations/batch-delete", json={"ids": ids[1:]})),
        "batch_delete_empty": view(await other.call("POST", "/agent/v1/conversations/batch-delete", json={"ids": []})),
    }
    left = (await other.call("GET", "/agent/v1/conversations")).json["data"]
    return out | {"left": [item for item in left if item["conversationId"] in ids]}


# 会占用 me 的并发名额，不能和其他场景同时跑
EXCLUSIVE = {"quota"}

if __name__ == "__main__":
    sys.stdout.write("\n".join(f"{name}: {inspect.getdoc(run) or ''}" for name, run in REGISTRY.items()) + "\n")
