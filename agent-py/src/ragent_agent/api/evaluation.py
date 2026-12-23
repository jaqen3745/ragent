"""检索评测：只跑检索，不作答。前端路径是 Java 的 /rag/eval，由它转过来。"""

import time

from fastapi import APIRouter
from pydantic import BaseModel

from ragent_agent.api.deps import ServicesDep, UserDep
from ragent_agent.api.responses import ok

router = APIRouter(prefix="/agent/v1")


class EvalCommand(BaseModel):
    question: str


@router.post("/eval")
async def evaluate(user: UserDep, services: ServicesDep, body: EvalCommand):
    begin = time.monotonic()
    subs, evidence = await services.search.retrieve(body.question)
    chunks = list({chunk.id: chunk for item in evidence for chunk in item.chunks}.values())
    doc_ids = [business_id(chunk.doc_name) for chunk in chunks]
    return ok({
        "retrievedDocIds": list(dict.fromkeys(doc_id for doc_id in doc_ids if doc_id)),
        "retrievedChunkIds": [chunk.id for chunk in chunks],
        "retrievedContexts": [chunk.text for chunk in chunks],
        "retrievedContextDocIds": doc_ids,
        "hasKb": bool(chunks),
        "subIntents": [sub.text for sub in subs],
        "intentLeafIds": [sub.intents[0].node.id if sub.intents else None for sub in subs],
        "latencyMs": int((time.monotonic() - begin) * 1000),
    })


def business_id(doc_name: str | None) -> str | None:
    """评测集用去掉扩展名的文档名指代文档。"""
    if not doc_name:
        return None
    stem, dot, extension = doc_name.rpartition(".")
    return stem if stem and dot and extension else doc_name
