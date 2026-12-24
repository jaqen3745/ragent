"""Java 传来的请求参数。"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from pydantic.alias_generators import to_camel

from ragent_ingest.chunking.budget import Budget
from ragent_ingest.conditions import Condition
from ragent_ingest.parsers.registry import FILE_TYPES

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _Request(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)


class VectorSpec(_Request):
    # 知识库自己的向量模型，不能换成别的
    model: Text
    dimension: int = Field(gt=0)


class Task(_Request):
    """一项加工。提示词为空就用默认的，用户提示词里可以写 {{text}}、{{fileName}} 等。"""

    type: str
    system_prompt: str | None = None
    user_prompt_template: str | None = None


class _Processing(_Request):
    # 为空时用 standard 档的模型
    model_id: str | None = None
    tasks: list[Task] = []
    condition: Condition | None = None

    @field_validator("model_id")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        return value and value.strip() or None

    def _check_tasks(self, step: str, allowed: set[str]) -> None:
        kinds = [task.type for task in self.tasks]
        if not kinds:
            raise ValueError(f"{step}至少要选一项")
        if unknown := sorted(set(kinds) - allowed):
            raise ValueError(f"{step}不支持 {'、'.join(unknown)}，可以选 {'、'.join(sorted(allowed))}")
        if len(set(kinds)) != len(kinds):
            raise ValueError(f"{step}里同一项加了两次")


class Enhancer(_Processing):
    """全文加工，在分块之前。"""

    @model_validator(mode="after")
    def check(self) -> Self:
        if any(task.type == "questions" for task in self.tasks):
            raise ValueError("“问题”已经改到分块加工里，请重新编辑数据通道")
        self._check_tasks("全文加工", {"context_enhance", "keywords", "metadata"})
        return self


class Enricher(_Processing):
    """分块加工，在向量化之前。"""

    @model_validator(mode="after")
    def check(self) -> Self:
        self._check_tasks("分块加工", {"keywords", "summary", "questions", "metadata"})
        return self


class Processing(_Request):
    """数据通道比直接分块多出来的部分。"""

    # 空表示不限制
    allowed_types: list[str] = []
    enhancer: Enhancer | None = None
    enricher: Enricher | None = None

    @field_validator("allowed_types")
    @classmethod
    def known_types(cls, value: list[str]) -> list[str]:
        if unknown := [item for item in value if item not in FILE_TYPES]:
            raise ValueError(f"不认识的文件类型 {'、'.join(unknown)}，可以选 {'、'.join(FILE_TYPES)}")
        return value

    @property
    def model_ids(self) -> set[str]:
        return {step.model_id for step in (self.enhancer, self.enricher) if step and step.model_id}


class DocumentRequest(_Request):
    document_id: Text
    file_name: str = ""
    mime_type: Text
    # 图片存好以后的公开地址前缀，分块里的图片链接要用
    asset_base_url: str
    parse_profile: Literal["fast", "fidelity"] = "fast"
    budget: Budget
    vector: VectorSpec
    # 直接分块时为空
    processing: Processing | None = None


class EmbeddingRequest(_Request):
    vector: VectorSpec
    texts: list[str] = Field(min_length=1, max_length=1000)
