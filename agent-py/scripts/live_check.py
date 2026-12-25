"""用真实模型走一遍完整流程，看行为和落库，不逐字比对。

被测服务要指向真实模型，并把上下文窗口调小好触发压缩，例如：
  AGENT_MODEL_URL=https://dashscope.aliyuncs.com AGENT_MEMORY_CONTEXTWINDOWCHARS=20000 scripts/infra.sh agent 9094
  scripts/infra.sh java 9194 9094
  python -m scripts.live_check http://127.0.0.1:9194

只想跑其中几组就写在后面：business、compaction、memory、mixed、autonomy。autonomy 用默认的上下文窗口和步数上限。
"""

import asyncio
import random
import sys
import uuid

import psycopg
from psycopg.rows import tuple_row
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from tests.support.client import AgentClient, Reply

ADMIN = "2001523723396308993"
MACBOOK_ORDER = "1990000000000000102"
failures: list[str] = []


def check(name: str, ok: object, detail: object = "") -> None:
    print("通过" if ok else "失败", name, str(detail)[:150].replace("\n", " "), flush=True)
    if not ok:
        failures.append(name)


def answer(reply: Reply) -> str:
    return "".join(d["delta"] for name, d in reply.events if name == "message" and d["type"] == "answer")


def tools(reply: Reply) -> list[str]:
    return [d["name"] for name, d in reply.events if name == "block" and d.get("status") == "running"]


class Chat:
    """一个会话。遇到确认卡片时按 approve 处理，直到有最终答复。"""

    def __init__(self, client: AgentClient):
        self.client = client
        self.id: str | None = None
        self.confirmed: list[str] = []

    async def say(self, text: str, *, approve: bool = True, on_event=None) -> tuple[Reply, list[str]]:
        reply = await self.client.chat(text, self.id, on_event)
        if reply.json:
            return reply, []
        self.id = reply.first("meta")["conversationId"]
        used = tools(reply)
        for _ in range(5):
            card = reply.first("confirm")
            if card is None:
                break
            self.confirmed += [call["name"] for call in card["calls"]]
            reply = await self.client.confirm(self.id, card["messageId"], approve)
            used += tools(reply)
        return reply, used


class Database:
    def __init__(self):
        self.params = load_settings().pg_params

    async def rows(self, sql: str, *args, db: str | None = None) -> list[tuple]:
        params = self.params | ({"dbname": db} if db else {})
        async with await psycopg.AsyncConnection.connect(**params, row_factory=tuple_row, autocommit=True) as conn:
            cursor = await conn.execute(sql, args)
            return await cursor.fetchall() if cursor.description else []


async def new_client(url: str, user_id: str) -> AgentClient:
    token = uuid.uuid4().hex
    async with Redis(**load_settings().redis_params) as redis:
        await redis.set(f"Authorization:login:token:{token}", user_id, ex=3600)
    return AgentClient(url, token)


async def new_user(db: Database) -> str:
    user = "9" + str(uuid.uuid4().int)[:18]
    await db.rows("INSERT INTO t_user (id, username, password, role) VALUES (%s, %s, '-', 'user')", user, f"live-{user}")
    return user


async def business(url: str, db: Database) -> None:
    chat = Chat(await new_client(url, ADMIN))
    reply, used = await chat.say("AirPods 拆封了还能七天无理由退吗？")
    check("知识问答：检索后作答", "search_knowledge" in used and "不" in answer(reply), answer(reply))
    reply, used = await chat.say("我的 iPad 到哪了？")
    check("查询：调用订单或物流工具", {"query_order", "query_logistics"} & set(used), used)

    # 要像真名，审核模型会把乱码似的名字当成注入拦掉
    name = random.choice("王李张刘陈杨赵黄") + random.choice(["小明", "思雨", "浩然", "子涵", "文博", "雅琴"])
    ask = f"把 MacBook 那单的收货人改成{name}，手机号和地址不变，我确认，直接提交"
    current = "SELECT receiver_name FROM t_order WHERE order_no = %s"
    # 入口审核偶尔会误拦这句话，被拦就再问一次，不然后面都测不到
    for _ in range(4):
        reply, used = await chat.say(ask, approve=False)
        if not reply.json:
            break
        print("    被入口审核误拦，重问")
    [(before,)] = await db.rows(current, MACBOOK_ORDER, db="ragent_bit")
    check("写操作：先加载手册再弹确认", "load_skill" in used and "change_address" in chat.confirmed, used)
    check("写操作：拒绝后没有执行", before != name, answer(reply))
    reply, used = await chat.say("刚才点错了，重新提交这次修改")
    [(after,)] = await db.rows(current, MACBOOK_ORDER, db="ragent_bit")
    check("写操作：同意后生效", after == name, answer(reply))

    async def stop_early(event) -> None:
        if event[0] == "message" and event[1]["type"] == "answer" and len(seen) < 1:
            seen.append(await chat.client.stop(task[0]))
        elif event[0] == "meta":
            task.append(event[1]["taskId"])

    seen: list = []
    task: list[str] = []
    reply, _ = await chat.say("写一段 300 字的 MacBook 保养建议，不用查资料", on_event=stop_early)
    check("输出中停止", reply.first("cancel"), answer(reply))
    reply, _ = await chat.say("不用写了。iPad 那单的运单号是多少？")
    check("停止后接着问", "SEEDSF0000000103" in answer(reply), answer(reply))
    deleted = await chat.client.call("DELETE", f"/agent/v1/conversations/{chat.id}")
    check("删除会话", deleted.json["success"] and await chat.client.messages(chat.id) == [])
    await chat.client.close()


async def compaction(url: str, db: Database) -> None:
    chat = Chat(await new_client(url, await new_user(db)))
    statuses = []
    # 摘要提示词规定：限制条件必须保留，已经答完的咨询可以丢。所以拿第一句里的预算和暂缓来检查
    for question in ("我打算买台 MacBook，预算不能超过 8000 元，等我确认前先别下单。先查下 AirPods 拆封了还能退吗？",
                     "公司年休假有多少天？", "打印机怎么连接？", "VPN 连不上怎么办？", "试用期最长多久？",
                     "电脑密码忘了怎么重置？", "公司的开票抬头是什么？"):
        reply, _ = await chat.say(question)
        statuses.append((reply.first("finish") or {}).get("messageStatus"))
        # 每轮查多少资料由模型决定，触发的时机不固定
        rows = await db.rows(
            "SELECT context_chars_before, context_chars_after FROM t_agent_context_compaction"
            " WHERE conversation_id = %s ORDER BY generation", chat.id)
        if rows:
            break
    check("长对话每轮都正常结束", set(statuses) == {"NORMAL"}, statuses)
    check("触发了压缩且变短", rows and all(after < before for before, after in rows), rows)
    reply, _ = await chat.say("我买 MacBook 的预算是多少？现在能直接帮我下单吗？直接回答，不用查")
    check("压缩后还记得早期的限制", "8000" in answer(reply).replace(",", ""), answer(reply))
    reply, used = await chat.say("查一下我的 iPad 那单到哪了")
    check("压缩后工具调用正常", used and reply.first("finish")["messageStatus"] == "NORMAL", answer(reply))
    await chat.client.close()


async def memory(url: str, db: Database) -> None:
    user = await new_user(db)
    client = await new_client(url, user)

    async def stored() -> list[str]:
        sql = "SELECT content FROM t_agent_memory WHERE user_id = %s AND invalid_at IS NULL ORDER BY id"
        return [row[0] for row in await db.rows(sql, user)]

    _, used = await Chat(client).say("请记住：我买手机只要黑色的，另外我住在上海")
    items = await stored()
    check("记住", "flush_memory" in used and any("黑" in i for i in items) and any("上海" in i for i in items), items)
    reply, _ = await Chat(client).say("你还记得我喜欢什么颜色的手机吗？")
    check("换个会话还记得", "黑" in answer(reply), answer(reply))
    await Chat(client).say("忘掉我的手机颜色偏好")
    items = await stored()
    check("忘掉指定的一条", not any("黑" in i for i in items) and any("上海" in i for i in items), items)
    await Chat(client).say("把你记住的关于我的信息全部清空")
    check("清空", await stored() == [], await stored())
    await client.close()


async def mixed(url: str, db: Database) -> None:
    """既要查规定、又要查业务数据的，两边都要查，最后都要答到。"""
    chat = Chat(await new_client(url, ADMIN))
    reply, used = await chat.say("我的 iPad 现在到哪了？另外看看耳机拆封后能不能无理由退，再告诉我有哪些能用的优惠券")
    check("几件事都查了", "search_knowledge" in used and {"query_order", "query_logistics"} & set(used)
          and "query_coupons" in used, used)
    text = answer(reply)
    check("几件事都答到了", "退" in text and "券" in text and "iPad" in text, text)


async def autonomy(url: str, db: Database) -> None:
    """会不会自己规划、追查、承认没有、停下来再接着做。"""
    user = await new_user(db)
    client = await new_client(url, user)

    async def record(chat: Chat) -> dict:
        rows = await db.rows("SELECT record FROM t_agent_task WHERE conversation_id = %s ORDER BY question_message_id DESC"
                             " LIMIT 1", chat.id)
        return rows[0][0] if rows else {}

    chat = Chat(client)
    reply, used = await chat.say("电脑密码忘了怎么重置？")
    check("简单问题直接答", used and not {"plan_task", "note_finding", "finish_task"} & set(used), used)
    check("简单问题也有依据", "**依据**" in answer(reply), answer(reply)[-150:])

    chat = Chat(client)
    reply, used = await chat.say("我还在试用期，想弄清楚两件事：转正要准备什么材料、怎么评审？转正以后年度调薪的流程是什么？都要写明出处")
    found = await record(chat)
    documents = {source["title"] for source in found.get("sources", []) if source["id"] in found["cited"]}
    check("跨文档问题引用了两份资料", len(documents) >= 2, documents)
    check("过程有记录", found.get("moves") and found["metrics"]["tokens"] > 0, found.get("metrics"))
    print("  步骤", used, "完成情况", found.get("outcome"), found.get("stoppedBy"), flush=True)

    chat = Chat(client)
    reply, used = await chat.say("公司今年年会的预算是多少？在哪个酒店办？")
    found = await record(chat)
    check("没有的如实说没有", any(word in answer(reply) for word in ("没有", "未", "查不到")), answer(reply))
    check("不把没有说成有", found.get("outcome") != "answered" or not found["cited"], (found.get("outcome"), used))

    chat = Chat(client)
    task: list[str] = []

    async def stop_after_plan(event) -> None:
        if event[0] == "meta":
            task.append(event[1]["taskId"])
        elif event[0] == "block" and event[1].get("name") == "plan_task" and event[1].get("ok") and task:
            await client.stop(task.pop())

    goal = "分几步查清楚：新员工从报到到转正，要经过哪些培训、考核和评审？先列出计划再查"
    reply, used = await chat.say(goal, on_event=stop_after_plan)
    check("列出计划后停下来", reply.first("cancel") and "plan_task" in used, used)
    reply, used = await chat.say("继续")
    found = await record(chat)
    check("继续时接的是原来的任务", found.get("goal") == goal and found["followups"] == ["继续"],
          (found.get("goal"), found.get("followups"), used))
    await client.close()


async def main() -> None:
    url, db = sys.argv[1], Database()
    groups = {"business": business, "compaction": compaction, "memory": memory, "mixed": mixed, "autonomy": autonomy}
    chosen = sys.argv[2:] or list(groups)
    results = await asyncio.gather(*(groups[name](url, db) for name in chosen), return_exceptions=True)
    for error in results:
        if isinstance(error, BaseException):
            check("场景没有异常", False, f"{type(error).__name__}: {error}")
    sys.exit(f"未通过: {failures}" if failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
