"""跑评测。用法见 __init__.py。

直接连配置里的数据库、Redis 和模型，不经过 Java。只用知识库工具，不碰业务数据和用户记忆。
"""

import argparse
import asyncio
import dataclasses
import json
import logging
from pathlib import Path
from typing import Any

from ragent_agent.config import load_settings
from ragent_agent.evaluation.cases import Case, load_cases
from ragent_agent.evaluation.judge import Verdict, judge
from ragent_agent.evaluation.metrics import measure
from ragent_agent.evaluation.report import render_report
from ragent_agent.explorer import Exploration, Mode
from ragent_agent.knowledge.repository import KnowledgeRepository
from ragent_agent.retrieval.repository import RetrievalRepository
from ragent_agent.services import Services, open_services
from ragent_agent.trace.explain import Explainer

log = logging.getLogger("ragent_agent.evaluation")


async def run_one(
    services: Services, explainer: Explainer, case: Case, mode: Mode, gate: asyncio.Semaphore, judge_model: str | None
) -> dict[str, Any]:
    result: dict[str, Any] = {"case": case.id, "tags": case.tags, "mode": str(mode)}
    async with gate:
        try:
            found = await services.explorer.explore(case.question, mode, recording=True)
            result["exploration"] = dataclasses.asdict(dataclasses.replace(found, trace=None))
            verdict = await judge(services.router, case, found.answer, judge_model)
            result |= {"verdict": verdict.model_dump(), "metrics": measure(case, found, verdict)}
            result["lost"] = await trace_losses(explainer, case, found, verdict)
            if result["lost"] and found.trace:
                result["spans"] = found.trace.spans
        except Exception as e:
            log.exception("用例出错: %s（%s）", case.id, mode)
            result["error"] = str(e) or type(e).__name__
    log.info("完成: %s（%s）", case.id, mode)
    return result


async def trace_losses(explainer: Explainer, case: Case, found: Exploration, verdict: Verdict) -> list[dict[str, Any]]:
    """没答对的要点，各自丢在哪一步。"""
    losses = []
    for point, covered in zip(case.key_points, verdict.covered, strict=True):
        if covered or not point.quote or not found.trace:
            continue
        reason = await explainer.why(found.trace, point.quote)
        losses.append({"point": point.text, "layer": str(reason.layer), "summary": reason.summary,
                       "details": list(reason.details)})
    return losses


async def main(args: argparse.Namespace) -> None:
    cases, modes = load_cases(args.cases), [Mode(name) for name in args.modes.split(",")]
    gate = asyncio.Semaphore(args.concurrency)
    args.out.mkdir(parents=True, exist_ok=True)
    results = []
    async with open_services(load_settings()) as services:
        explainer = Explainer(KnowledgeRepository(services.pool), RetrievalRepository(services.pool), services.router)
        jobs = [run_one(services, explainer, case, mode, gate, args.judge) for _ in range(args.repeat) for case in cases for mode in modes]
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
    parser.add_argument("--repeat", type=int, default=1, help="每个用例跑几遍，模型输出有波动，正式对比建议 3 遍以上")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--judge", help="评判用哪个模型，填 ai.chat.candidates 里的编号，不填用 standard 档")
    parser.add_argument("--out", type=Path, default=Path("evaluation-result"))
    asyncio.run(main(parser.parse_args()))
