from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Chunk:
    id: str
    text: str
    collection: str
    score: float
    # 只有真正经过精排才有，判断够不够相关靠它
    rerank_score: float | None = None
    doc_id: str | None = None
    doc_name: str | None = None
    index: int | None = None
    # 文档最近一次入库更新的日期，不是制度的生效日期
    updated: date | None = None

    @property
    def trace_item(self) -> tuple[str, float | None, str]:
        place = f"《{self.doc_name}》" if self.doc_name else ""
        place += f"第 {self.index + 1} 段" if self.index is not None else ""
        score = self.score if self.rerank_score is None else self.rerank_score
        return self.id, round(score, 4), place


@dataclass(frozen=True)
class IntentNode:
    id: str
    name: str
    parent_id: str | None
    # 从根到自己的名字，用 > 连接
    full_path: str
    description: str | None = None
    collections: tuple[str, ...] = ()
    prompt_snippet: str | None = None
    mcp_tool_id: str | None = None
    require_confirm: bool = False
