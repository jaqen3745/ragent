from fastapi import APIRouter
from pydantic import BaseModel

from ragent_agent.api.deps import ServicesDep, UserDep, ok

router = APIRouter(prefix="/agent/v1")


class TitleRequest(BaseModel):
    title: str | None = None


class BatchDeleteRequest(BaseModel):
    ids: list[str] = []


@router.get("/meta")
async def meta(user: UserDep, services: ServicesDep):
    agent = services.settings.agent
    mcp = await services.factory.has_mcp_tools()
    return ok({
        "framework": "Pydantic AI",
        "model": agent.chat.model,
        "maxIters": agent.max_iters,
        "capabilities": ["react", "knowledge-base", *(["mcp-tools"] if mcp else [])],
        "toolProvider": "native + mcp" if mcp else "native",
        "mcpConfigured": mcp,
    })


@router.get("/conversations")
async def list_conversations(user: UserDep, services: ServicesDep):
    return ok(await services.store.list_conversations(user.user_id))


@router.post("/conversations/batch-delete")
async def batch_delete(user: UserDep, services: ServicesDep, body: BatchDeleteRequest):
    await services.store.delete(body.ids, user.user_id)
    return ok()


@router.get("/conversations/{conversation_id}/messages")
async def list_messages(user: UserDep, services: ServicesDep, conversation_id: str):
    return ok(await services.store.list_messages(conversation_id, user.user_id))


@router.put("/conversations/{conversation_id}/title")
async def rename(user: UserDep, services: ServicesDep, conversation_id: str, body: TitleRequest):
    await services.store.rename(conversation_id, user.user_id, body.title)
    return ok()


@router.delete("/conversations/{conversation_id}")
async def delete(user: UserDep, services: ServicesDep, conversation_id: str):
    await services.store.delete([conversation_id], user.user_id)
    return ok()
