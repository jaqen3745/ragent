"""给 Java 调用的接口，不直接对前端。参数校验、会话锁和限流都在 Java 做完了，见 docs/contract.md。"""

from fastapi import APIRouter
from pydantic import BaseModel

from ragent_agent.api.deps import ServicesDep, UserDep
from ragent_agent.api.responses import ok
from ragent_agent.chat.stream import EventStreamResponse

router = APIRouter(prefix="/agent/v1")


class AskCommand(BaseModel):
    taskId: str
    conversationId: str
    # 新会话的 ID 由 Java 生成，因为要先拿它加锁
    created: bool
    question: str


class ConfirmCommand(BaseModel):
    taskId: str
    conversationId: str
    messageId: str
    approved: bool


class StopCommand(BaseModel):
    taskId: str


@router.post("/chat")
async def chat(user: UserDep, services: ServicesDep, body: AskCommand):
    # PostgreSQL 存不了 NUL 字符
    question = body.question.replace("\x00", "")
    stream = await services.chat.ask(user.user_id, body.taskId, body.conversationId, question, created=body.created)
    return EventStreamResponse(stream)


@router.post("/chat/confirm")
async def confirm(user: UserDep, services: ServicesDep, body: ConfirmCommand):
    stream = await services.chat.confirm(
        user.user_id, body.taskId, body.conversationId, body.messageId, body.approved
    )
    return EventStreamResponse(stream)


@router.post("/stop")
async def stop(user: UserDep, services: ServicesDep, body: StopCommand):
    await services.chat.stop(user.user_id, body.taskId)
    return ok()


@router.get("/meta")
async def meta(user: UserDep, services: ServicesDep):
    agent = services.settings.agent
    mcp = await services.factory.has_business_tools()
    return ok({
        "framework": "Pydantic AI",
        "model": agent.chat.model,
        "maxIters": agent.max_iters,
        "capabilities": ["react", "knowledge-base", *(["mcp-tools"] if mcp else [])],
        "toolProvider": "native + mcp" if mcp else "native",
        "mcpConfigured": mcp,
    })
