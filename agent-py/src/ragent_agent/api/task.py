"""任务自主的查看和单独调用。现在 Java 没有转发这几个接口，只在内网直接调用。"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from ragent_agent.api.deps import ServicesDep, UserDep
from ragent_agent.api.responses import ok
from ragent_agent.errors import ClientError
from ragent_agent.explorer import Mode

router = APIRouter(prefix="/agent/v1")

_ADMIN = "admin"
# 和对话入口的上限一致
_QUESTION_MAX = 500


class ExploreCommand(BaseModel):
    question: str
    mode: Literal["rag", "react", "task"] = "task"


@router.get("/tasks/{question_message_id}")
async def task_record(user: UserDep, services: ServicesDep, question_message_id: str):
    """一个提问的完整过程：计划、行动、认知变化、结论和依据。只能看自己的。"""
    record = await services.records.load(user.user_id, question_message_id)
    if record is None:
        raise ClientError("没有这个任务的记录")
    return ok(record)


@router.post("/explore")
async def explore(user: UserDep, services: ServicesDep, body: ExploreCommand):
    """不带会话地回答一个问题。没有会话锁、限流和输入审核，所以只给管理员。"""
    if user.role != _ADMIN:
        raise ClientError("没有权限")
    question = body.question.replace("\x00", "").strip()
    if not question or len(question) > _QUESTION_MAX:
        raise ClientError(f"问题不能为空，也不能超过 {_QUESTION_MAX} 字")
    found = await services.explorer.explore(question, Mode(body.mode))
    return ok({
        "mode": found.mode, "answer": found.answer, "outcome": found.outcome, "record": found.record,
        "invalidCitations": found.invalid_citations, "documents": found.documents,
        "citedDocuments": found.cited_documents, "steps": found.steps, "tokens": found.tokens,
        "durationMs": found.duration_ms,
    })
