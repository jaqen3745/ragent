from dataclasses import dataclass, field


@dataclass(frozen=True)
class Chunk:
    id: str
    text: str
    collection: str
    score: float
    # 只有真正经过精排才有，证据闸门靠它判断
    rerank_score: float | None = None
    doc_id: str | None = None
    doc_name: str | None = None
    index: int | None = None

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
    examples: tuple[str, ...] = ()
    collections: tuple[str, ...] = ()
    top_k: int | None = None
    prompt_snippet: str | None = None
    mcp_tool_id: str | None = None
    require_confirm: bool = False


@dataclass(frozen=True)
class ScoredIntent:
    node: IntentNode
    score: float


@dataclass(frozen=True)
class SubQuestion:
    text: str
    intents: tuple[ScoredIntent, ...] = ()


@dataclass(frozen=True)
class Scope:
    """检索范围。directed 表示收窄到意图绑定的库，其余库只给少量补充名额。"""

    directed: bool
    collections: tuple[str, ...]
    supplement: tuple[str, ...] = ()
    intents: tuple[ScoredIntent, ...] = ()


@dataclass(frozen=True)
class Evidence:
    """一个子问题的检索结果。"""

    question: str
    chunks: tuple[Chunk, ...] = ()
    # 可以采用其回答要求的意图
    intent_ids: frozenset[str] = field(default_factory=frozenset)
