"""文本转向量。用 float32 的二进制传给 Java，再转成 base64，体积比 JSON 数字小一半以上。"""

import base64
from array import array
from collections.abc import AsyncIterator

from ragent_agent.errors import ClientError, ServiceError
from ragent_agent.llm.router import ModelCallError, ModelRouter
from ragent_ingest.spec import VectorSpec


async def embed(router: ModelRouter, texts: list[str], spec: VectorSpec) -> AsyncIterator[str]:
    """顺序和 texts 一致，算好一批给一批。"""
    try:
        async for vectors in router.embed_batches(texts, spec.model):
            for vector in vectors:
                if len(vector) != spec.dimension:
                    raise ClientError(f"向量模型 {spec.model} 输出 {len(vector)} 维，但数据库要求 {spec.dimension} 维，请换同维度的模型")
                yield encode(vector)
    except ModelCallError as e:
        raise ServiceError(f"向量化失败：{e}") from e


def encode(vector: list[float]) -> str:
    # x86 和 ARM 都是小端
    return base64.b64encode(array("f", vector).tobytes()).decode()
