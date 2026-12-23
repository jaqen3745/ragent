"""Java 传来的请求参数。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from pydantic.alias_generators import to_camel

from ragent_ingest.chunking.budget import Budget

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _Request(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)


class VectorSpec(_Request):
    # 知识库自己的向量模型，不能换成别的
    model: Text
    dimension: int = Field(gt=0)


class DocumentRequest(_Request):
    document_id: Text
    file_name: str = ""
    mime_type: Text
    # 图片存好以后的公开地址前缀，分块里的图片链接要用
    asset_base_url: str
    parse_profile: Literal["fast", "fidelity"] = "fast"
    budget: Budget
    vector: VectorSpec


class EmbeddingRequest(_Request):
    vector: VectorSpec
    texts: list[Text] = Field(min_length=1, max_length=20_000)
