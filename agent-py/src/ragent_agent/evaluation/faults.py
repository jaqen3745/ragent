"""故意制造麻烦，看还能不能答对。只在评测里装，正式代码不知道它的存在。

一次运行出一种故障，互不影响：装的时候各处包一层，要不要出错看当前这次运行的设置。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import httpx
from pydantic_ai.models.openai import OpenAIChatModel

from ragent_agent.llm.router import ModelCallError
from ragent_agent.retrieval.types import Chunk
from ragent_agent.services import Services


class Fault(StrEnum):
    # 第一次算向量失败
    EMBEDDING = "embedding"
    # 主模型的第二次请求连不上
    MODEL = "model"
    # 第一次检索只给不相干的那些资料
    MISLED = "misled"
    # 前两次检索什么都查不到
    BLIND = "blind"


@dataclass
class _Plan:
    fault: Fault
    # 需要的资料，MISLED 要把它们藏起来
    documents: frozenset[str]
    calls: int = 0

    def next(self) -> int:
        self.calls += 1
        return self.calls


_plan: ContextVar[_Plan | None] = ContextVar("evaluation_fault", default=None)


@contextmanager
def inject(fault: Fault | None, documents: list[str]) -> Iterator[None]:
    token = _plan.set(_Plan(fault, frozenset(documents)) if fault else None)
    try:
        yield
    finally:
        _plan.reset(token)


def _hit(fault: Fault) -> _Plan | None:
    plan = _plan.get()
    return plan if plan and plan.fault is fault else None


def install(services: Services, model: OpenAIChatModel) -> None:
    router, engine = services.router, services.space.engine
    embed, refine = router.embed, engine.refine

    async def flaky_embed(text: str, model_id: str) -> list[float]:
        if (plan := _hit(Fault.EMBEDDING)) and plan.next() == 1:
            raise ModelCallError("评测故意制造的故障")
        return await embed(text, model_id)

    async def flaky_refine(question: str, chunks: list[Chunk], *args: Any) -> list[Chunk]:
        if (plan := _hit(Fault.BLIND)) and plan.next() <= 2:
            return []
        found = await refine(question, chunks, *args)
        if (plan := _hit(Fault.MISLED)) and plan.next() == 1:
            return [chunk for chunk in found if chunk.doc_name not in plan.documents]
        return found

    async def flaky_request(request: httpx.Request) -> None:
        if (plan := _hit(Fault.MODEL)) and plan.next() == 2:
            raise httpx.ConnectError("评测故意制造的故障", request=request)

    router.embed, engine.refine = flaky_embed, flaky_refine
    model.client._client.event_hooks["request"].append(flaky_request)
