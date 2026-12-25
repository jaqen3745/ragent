"""trace 模式的命令行，用法见 __init__.py。"""

import argparse
import asyncio
from typing import Any

import httpx
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis

from ragent_agent.config import load_settings
from ragent_agent.knowledge.repository import KnowledgeRepository
from ragent_agent.llm.router import ModelRouter
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.trace.checks import Tree, label
from ragent_agent.trace.explain import Explainer
from ragent_agent.trace.recorder import RunTrace
from ragent_agent.trace.store import EVERYONE, TraceMode, TraceStore

_LINE_MAX = 160


async def main(args: argparse.Namespace) -> None:
    settings = load_settings()
    async with (
        Redis(**settings.redis_params) as redis,
        AsyncConnectionPool(kwargs=settings.pg_params, min_size=1, max_size=2, open=False) as pool,
        httpx.AsyncClient() as http,
    ):
        mode, store = TraceMode(redis), TraceStore(pool)
        match args.command:
            case "on":
                await mode.enable(args.user or EVERYONE, args.minutes)
                print(f"已打开，{'用户 ' + args.user if args.user else '所有人'}，{args.minutes} 分钟后自动关")
            case "off":
                print(f"已关闭：{'、'.join(await mode.disable()) or '本来就没开'}")
            case "list":
                for scope, seconds in (await mode.active()).items():
                    print(f"开着：{scope}，还剩 {seconds // 60} 分钟")
                for run in await store.recent(args.limit):
                    print_summary(run)
            case "show":
                for run in await found(store, args.id):
                    print_summary(run)
                    print_steps(run)
            case "why":
                explainer = Explainer(KnowledgeRepository(pool), RetrievalRepository(pool), ModelRouter(settings.ai, http))
                for run in await found(store, args.id):
                    print_summary(run)
                    verdict = await explainer.why(RunTrace(run["trace_id"], run["spans"]), args.phrase)
                    print(f"  → {verdict.layer}问题：{verdict.summary}")
                    for line in verdict.details:
                        print(f"     {line}")


async def found(store: TraceStore, key: str) -> list[dict[str, Any]]:
    runs = await store.find(key)
    if not runs:
        raise SystemExit("没有这次运行的链路。trace 模式打开之后的运行才有，并且只留 7 天")
    return runs


def print_summary(run: dict[str, Any]) -> None:
    print(f"\n{run['create_time']:%m-%d %H:%M:%S} {run['task_id']} {run['outcome']} {run['duration_ms'] / 1000:.1f} 秒"
          f" {run['model']} 指纹 {run['fingerprint']}  {line(run['question'] or '')}")
    for issue in run["issues"]:
        print(f"  ! {issue['rule']}：{issue['where']}：{line(issue['text'])}")


def print_steps(run: dict[str, Any]) -> None:
    tree = Tree(run["spans"])

    def walk(step: dict[str, Any], depth: int) -> None:
        marks = [f"{step['ms']}ms"]
        if "out" in step:
            marks.append(f"{len(step['in'])} → {len(step['out'])}" if "in" in step else f"得到 {len(step['out'])}")
        if "outputTokens" in step:
            marks.append(f"token {step.get('inputTokens', 0)}/{step['outputTokens']}")
        if step.get("error"):
            marks.append("出错")
        print(f"  {step['at']:>7}ms {'  ' * depth}{label(step)}  {'，'.join(marks)}")
        if step.get("tool") or step.get("error"):
            for name, text in (("入", step.get("input")), ("出", step.get("output")), ("错", step.get("error"))):
                if text:
                    print(f"            {'  ' * depth}{name}：{line(str(text))}")
        for child in tree.children(step):
            walk(child, depth + 1)

    walk(tree.root, 0)


def line(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _LINE_MAX else text[:_LINE_MAX] + "…"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m ragent_agent.trace", description="trace 模式")
    commands = parser.add_subparsers(dest="command", required=True)
    on = commands.add_parser("on", help="打开")
    on.add_argument("--user", help="只对这个用户 ID 开，不写就是所有人")
    on.add_argument("--minutes", type=int, default=30)
    commands.add_parser("off", help="关闭")
    recent = commands.add_parser("list", help="最近的运行和发现的问题")
    recent.add_argument("-n", "--limit", type=int, default=20)
    show = commands.add_parser("show", help="一次运行的每一步")
    show.add_argument("id", help="任务 ID、提问的消息 ID 或会话 ID")
    why = commands.add_parser("why", help="一句原文丢在哪一步")
    why.add_argument("id", help="任务 ID、提问的消息 ID 或会话 ID")
    why.add_argument("phrase", help="正确答案在资料里的原话")
    asyncio.run(main(parser.parse_args()))
