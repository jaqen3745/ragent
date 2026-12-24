"""分块参数。默认值在 Java 那边，这里只校验。"""

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

MAX_CHARS_LIMIT = 8192
WHOLE_DOCUMENT = -1


class Budget(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)

    # 目标大小，不是硬上限；-1 表示整篇不分块
    max_chars: int = Field(ge=WHOLE_DOCUMENT, le=MAX_CHARS_LIMIT)
    # 段落被切开时相邻两片重复多少字，也是往回找句号的最大距离
    overlap_chars: int = Field(ge=0)
    rows_per_chunk: int = Field(ge=WHOLE_DOCUMENT, le=1000)
    # 为了不切断一整节、一张表，最多可以超出目标几倍
    tolerance_factor: int = Field(default=3, ge=1, le=8)

    @model_validator(mode="after")
    def check(self):
        if not self.whole_document:
            if not self.max_chars or self.rows_per_chunk < 1:
                raise ValueError("块大小和每块行数必须大于 0")
            if self.overlap_chars >= self.max_chars:
                raise ValueError("块重叠必须小于块大小")
        return self

    @property
    def whole_document(self) -> bool:
        return self.max_chars == WHOLE_DOCUMENT

    @property
    def tolerance_chars(self) -> int:
        return min(self.max_chars * self.tolerance_factor, MAX_CHARS_LIMIT)
