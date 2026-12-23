"""数据通道里某一步的执行条件：几条“字段 + 比较 + 值”，全部满足才执行。"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

_TEXT_FIELDS = {"fileType": "文件类型", "fileName": "文件名"}
_NUMBER_FIELDS = {"fileSize": "文件大小", "textLength": "文本长度", "chunkCount": "分块数"}
_OPERATORS = {"eq": "等于", "ne": "不等于", "contains": "包含", "not_contains": "不包含", "gt": "大于", "gte": "不小于",
              "lt": "小于", "lte": "不大于"}
_NUMBER_OPERATORS = {"eq", "ne", "gt", "gte", "lt", "lte"}
_TEXT_OPERATORS = {"eq", "ne", "contains", "not_contains"}


@dataclass(frozen=True)
class Facts:
    """判断条件时能用的信息。"""

    # PDF、WORD、MARKDOWN 这样的大类，见 registry.file_type
    fileType: str
    fileName: str
    # 字节
    fileSize: int
    textLength: int
    # 分块之前是 0
    chunkCount: int = 0


class Rule(BaseModel):
    model_config = ConfigDict(frozen=True)

    field: Literal["fileType", "fileName", "fileSize", "textLength", "chunkCount"]
    operator: Literal["eq", "ne", "contains", "not_contains", "gt", "gte", "lt", "lte"]
    value: str | int | float

    @model_validator(mode="after")
    def check(self):
        numeric = self.field in _NUMBER_FIELDS
        if self.operator not in (_NUMBER_OPERATORS if numeric else _TEXT_OPERATORS):
            raise ValueError(f"{self.label}不能用“{_OPERATORS[self.operator]}”")
        if numeric:
            try:
                float(self.value)
            except ValueError:
                raise ValueError(f"{self.label}要填数字") from None
        elif not str(self.value).strip():
            raise ValueError(f"{self.label}的值不能为空")
        return self

    @property
    def label(self) -> str:
        return (_TEXT_FIELDS | _NUMBER_FIELDS)[self.field]

    def matches(self, facts: Facts) -> bool:
        actual = getattr(facts, self.field)
        if self.field in _NUMBER_FIELDS:
            left, right = actual, float(self.value)
        else:
            left, right = actual.strip().lower(), str(self.value).strip().lower()
        match self.operator:
            case "eq":
                return left == right
            case "ne":
                return left != right
            case "contains":
                return right in left
            case "not_contains":
                return right not in left
            case "gt":
                return left > right
            case "gte":
                return left >= right
            case "lt":
                return left < right
            case "lte":
                return left <= right

    def __str__(self) -> str:
        value = f"{float(self.value) / 1024:g} KB" if self.field == "fileSize" else self.value
        return f"{self.label}{_OPERATORS[self.operator]} {value}"


class Condition(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    all: list[Rule]

    def unmet(self, facts: Facts) -> Rule | None:
        """第一条不满足的，全部满足时返回 None。"""
        return next((rule for rule in self.all if not rule.matches(facts)), None)
