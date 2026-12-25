"""跑评测。用法见 __init__.py。

直接连配置里的数据库、Redis 和模型，不经过 Java。只用知识库工具，不碰业务数据和用户记忆。
"""

import argparse
import asyncio
import dataclasses
import json
import logging
import statistics
import time
from pathlib import Path
from typing import Any

from ragent_agent.config import load_settings
from ragent_agent.evaluation.cases import Case, load_cases
from ragent_agent.evaluation.faults import Fault, inject, install
from ragent_agent.evaluation.judge import Verdict, judge
from ragent_agent.evaluation.metrics import measure
from ragent_agent.evaluation.report import render_report
from ragent_agent.explorer import Exploration, Mode
from ragent_agent.knowledge.repository import KnowledgeRepository
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.services import Services, open_services
from ragent_agent.trace.explain import Explainer
from ragent_agent.trace.timing import breakdown

log = logging.getLogger("ragent_agent.evaluation")

_QUICK_TOP = 5


async def run_one(
    services: Services, explainer: Explainer, case: Case, mode: Mode, fault: Fault | None, gate: asyncio.Semaphore,
    judge_model: str | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {"case": case.id, "tags": case.tags, "mode": str(mode), "fault": fault}
    async with gate:
        try:
            with inject(fault, case.documents):
                found = await services.explorer.explore(case.question, mode, recording=True)
            result["exploration"] = dataclasses.asdict(dataclasses.replace(found, trace=None))
            verdict = None if case.expect else await judge(services.router, case, found.answer, judge_model)
            result["metrics"] = measure(case, found, verdict)
            if verdict:
                result["verdict"] = verdict.model_dump()
            if found.trace:
                result["timing"] = breakdown(found.trace)
            result["lost"] = await trace_losses(explainer, case, found, verdict, result["metrics"])
            if result["lost"] and found.trace:
                result["spans"] = found.trace.spans
        except Exception as e:
            log.exception("用例出错: %s（%s）", case.id, mode)
            result["error"] = str(e) or type(e).__name__
    log.info("完成: %s（%s）", case.id, mode)
    return result


async def trace_losses(explainer: Explainer, case: Case, found: Exploration, verdict: Verdict | None,
                       metrics: dict[str, float | None]) -> list[dict[str, Any]]:
    """没答对的要点，各自丢在哪一步。按文字判分的题，只看推导时最先断在哪一环。"""
    if not found.trace:
        return []
    covered = verdict.covered if verdict else [bool(metrics["covered"])] * len(case.key_points)
    losses = []
    for point, fine in zip(case.key_points, covered, strict=True):
        if fine or not point.quote:
            continue
        reason = await explainer.why(found.trace, point.quote)
        losses.append({"point": point.text, "layer": str(reason.layer), "summary": reason.summary,
                       "details": list(reason.details)})
        if verdict is None and reason.layer in ("资料", "检索"):
            return losses[-1:]
    return losses if verdict else losses[-1:]


async def quick(services: Services, cases: list[Case], concurrency: int) -> str:
    """只查一次，看需要的文档在不在前几名、要多久。不调对话模型，一分钟内出结果。"""
    gate = asyncio.Semaphore(concurrency)

    async def one(case: Case) -> tuple[list[int | None], float]:
        async with gate:
            begin = time.monotonic()
            found = await services.space.search(case.question)
            names = [chunk.doc_name for chunk in getattr(found, "chunks", found)]
            return [names.index(name) + 1 if name in names else None for name in case.documents], time.monotonic() - begin

    rows = await asyncio.gather(*(one(case) for case in cases if case.documents))
    ranks = [rank for found, _ in rows for rank in found]
    first = [found[0] for found, _ in rows]
    hits = [sum(rank is not None and rank <= _QUICK_TOP for rank in part) / len(part) for part in (first, ranks)]
    seconds = statistics.median(took for _, took in rows)
    return (f"{len(rows)} 题。第一份要查的文档在前 {_QUICK_TOP} 名的占 {hits[0]:.0%}，全部所需文档占 {hits[1]:.0%}，"
            f"一次检索的中位数 {seconds:.2f} 秒（{concurrency} 个同时跑）")


async def main(args: argparse.Namespace) -> None:
    cases, modes = load_cases(args.cases), [Mode(name) for name in args.modes.split(",")]
    if args.only:
        cases = [case for case in cases if case.id.startswith(tuple(args.only.split(",")))]
    faults = [None if name == "none" else Fault(name) for name in args.faults.split(",")]
    gate = asyncio.Semaphore(args.concurrency)
    results = []
    async with open_services(load_settings()) as services:
        if args.quick:
            print(await quick(services, cases, args.concurrency))
            return
        args.out.mkdir(parents=True, exist_ok=True)
        install(services, services.factory.model)
        explainer = Explainer(KnowledgeRepository(services.pool), RetrievalRepository(services.pool), services.router)
        jobs = [run_one(services, explainer, case, mode, fault, gate, args.judge)
                for _ in range(args.repeat) for case in cases for mode in modes for fault in faults]
        with (args.out / "results.jsonl").open("w", encoding="utf-8") as file:
            # 跑完一个写一个，中途停了也留得下已有的
            for job in asyncio.as_completed(jobs):
                result = await job
                results.append(result)
                file.write(json.dumps(result, ensure_ascii=False, default=str) + "\n")
                file.flush()
    report = render_report(results, [str(mode) for mode in modes])
    (args.out / "report.md").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description="对比普通 RAG、普通工具循环和任务自主")
    parser.add_argument("cases", type=Path, help="用例文件，一行一个 JSON")
    parser.add_argument("--modes", default=",".join(Mode), help="要比较的方式，逗号分隔")
    parser.add_argument("--only", help="只跑编号以这些开头的，逗号分隔")
    parser.add_argument("--faults", default="none", help=f"故意制造的故障，逗号分隔：none,{','.join(Fault)}")
    parser.add_argument("--repeat", type=int, default=1, help="每个用例跑几遍，模型输出有波动，正式对比建议 3 遍以上")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--quick", action="store_true", help="只看检索能不能找到，不回答问题")
    parser.add_argument("--judge", help="评判用哪个模型，填 ai.chat.candidates 里的编号，不填用 standard 档")
    parser.add_argument("--out", type=Path, default=Path("evaluation-result"))
    asyncio.run(main(parser.parse_args()))
