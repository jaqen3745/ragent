from fastapi import APIRouter
from pydantic import BaseModel

from ragent_agent.api.deps import ServicesDep, UserDep, ok
from ragent_agent.chat.stream import EventStreamResponse
from ragent_agent.errors import ClientError

router = APIRouter(prefix="/agent/v1")

QUESTION_MAX = 500


class ConfirmRequest(BaseModel):
    conversationId: str | None = None
    messageId: str | None = None
    approved: bool = False


@router.get("/chat")
async def chat(user: UserDep, services: ServicesDep, question: str, conversationId: str | None = None):
    question = question.replace("\x00", "")
    if not question.strip():
        raise ClientError("问题不能为空")
    if len(question) > QUESTION_MAX:
        raise ClientError(f"问题过长，最多 {QUESTION_MAX} 字")
    return EventStreamResponse(await services.chat.ask(user.user_id, question, conversationId))


@router.post("/chat/confirm")
async def confirm(user: UserDep, services: ServicesDep, body: ConfirmRequest):
    stream = await services.chat.confirm(user.user_id, body.conversationId, body.messageId, body.approved)
    return EventStreamResponse(stream)


@router.post("/stop")
async def stop(user: UserDep, services: ServicesDep, taskId: str):
    await services.chat.stop(user.user_id, taskId)
    return ok()
