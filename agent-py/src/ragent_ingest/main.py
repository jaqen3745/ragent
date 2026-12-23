"""入库服务入口：uvicorn ragent_ingest.main:app --port 9092"""

import hmac
import logging
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from pydantic import ValidationError

from ragent_agent.api.responses import handle_errors, ok
from ragent_agent.config import Settings, load_settings
from ragent_agent.errors import ClientError, ServiceError
from ragent_agent.llm.router import ModelCallError, ModelRouter
from ragent_agent.tracing import Tracing
from ragent_ingest.embedding import embed
from ragent_ingest.parsers.image import data_url
from ragent_ingest.parsers.mineru import Mineru
from ragent_ingest.parsers.registry import Parsers
from ragent_ingest.pipeline import Pipeline
from ragent_ingest.spec import DocumentRequest, EmbeddingRequest, Processing
from ragent_ingest.stream import LineResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
# 每次模型请求一行，太吵
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger(__name__)


def build_pipeline(settings: Settings, http: httpx.AsyncClient, router: ModelRouter) -> Pipeline:
    image = settings.image_parse

    async def describe(data: bytes, mime: str) -> str:
        try:
            return await router.describe_image(data_url(data, mime), image.description_prompt, image.max_output_tokens)
        except ModelCallError as e:
            raise ServiceError(f"图片识别失败：{e}") from e

    return Pipeline(Parsers(Mineru(settings.mineru, http), describe, image.embedded_describe_enabled), router)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    # 配置有问题在这里就报，不等第一份文档
    token = settings.ingestion.service_token
    tracing = Tracing(settings.agent.trace, "ragent-ingest")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient(limits=httpx.Limits(max_connections=200)) as http:
            app.state.router = ModelRouter(settings.ai, http, tracing)
            app.state.pipeline = build_pipeline(settings, http, app.state.router)
            log.info("入库服务就绪, MinerU: %s", "已配置" if settings.mineru.api_key else "没有配置 key")
            yield
        tracing.shutdown()

    async def authorize(request: Request) -> None:
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()):
            raise ServiceError("入库服务的口令不对，请检查 rag.ingestion.service-token")

    app = FastAPI(title="ragent-ingest", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    handle_errors(app)

    @app.get("/healthz")
    async def healthz():
        return {"status": "up"}

    @app.post("/ingest/v1/documents", dependencies=[Depends(authorize)])
    async def documents(request: Annotated[str, Form()], file: Annotated[UploadFile, File()]):
        try:
            command = DocumentRequest.model_validate_json(request)
        except ValidationError as e:
            raise ClientError(f"入库参数不合法：{describe_errors(e)}") from e
        data = await file.read()

        async def work(emit) -> None:
            with tracing.run("ingest", user_id="", conversation_id="", task_id=command.document_id, reply_to=""):
                await app.state.pipeline.run(command, data, emit)

        return LineResponse(work)

    @app.post("/ingest/v1/embeddings", dependencies=[Depends(authorize)])
    async def embeddings(body: EmbeddingRequest):
        return ok({"vectors": [vector async for vector in embed(app.state.router, body.texts, body.vector)]})

    @app.post("/ingest/v1/pipelines/validate", dependencies=[Depends(authorize)])
    async def validate(request: Request):
        """保存数据通道前先检查，规则只在这里写一份。"""
        try:
            app.state.pipeline.check(Processing.model_validate_json(await request.body()))
        except ValidationError as e:
            raise ClientError(describe_errors(e)) from e
        return ok()

    return app


def describe_errors(e: ValidationError) -> str:
    """自己写的校验原样给用户看，框架的带上字段名。"""
    return "；".join(
        error["msg"].removeprefix("Value error, ") if error["type"] == "value_error" else f"{'.'.join(map(str, error['loc']))} {error['msg']}"
        for error in e.errors(include_url=False)
    )


app = create_app()
