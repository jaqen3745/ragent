"""检索参数。没搬过来的能力在配置里打开时直接启动失败，不静默忽略。"""

from dataclasses import dataclass

from ragent_agent.config import Settings


@dataclass(frozen=True)
class RetrievalSettings:
    rewrite: bool
    guidance: bool
    guidance_max_options: int
    rerank: bool
    top_k: int
    recall_budget: int
    candidate_limit: int
    min_intent_score: float
    confidence_threshold: float
    supplement_ratio: float
    timeout: float
    min_rerank_score: float
    include_doc_name: bool

    @classmethod
    def from_config(cls, settings: Settings) -> "RetrievalSettings":
        def search(path: str, default):
            return type(default)(settings.get(f"rag.search.{path}", default))

        def enabled(path: str, default: bool) -> bool:
            return str(settings.get(path, default)).lower() == "true"

        for path, expected in {"rag.vector.type": "pg", "rag.intent.type": "llm"}.items():
            if (actual := settings.get(path, expected)) != expected:
                raise ValueError(f"{path}={actual} 没有迁移到 Python，只支持 {expected}")
        for channel in ("keyword", "graph", "web-search"):
            if enabled(f"rag.search.channels.{channel}.enabled", False):
                raise ValueError(f"检索通道 {channel} 没有迁移到 Python，请关闭 rag.search.channels.{channel}.enabled")
        if not enabled("rag.search.channels.vector.enabled", True):
            raise ValueError("向量通道是唯一的检索通道，不能关闭")

        top_k = search("default-top-k", 10)
        recall = search("recall-budget", 20)
        result = cls(
            rewrite=enabled("rag.query-rewrite.enabled", True),
            guidance=enabled("rag.guidance.enabled", True),
            guidance_max_options=int(settings.get("rag.guidance.max-options", 6)),
            rerank=enabled("rag.rerank.enabled", True),
            top_k=top_k,
            recall_budget=recall if recall > 0 else top_k,
            candidate_limit=search("fusion.rerank-candidate-limit", 40),
            min_intent_score=search("scope.min-intent-score", 0.4),
            confidence_threshold=search("scope.confidence-threshold", 0.6),
            supplement_ratio=search("scope.supplement-ratio", 0.25),
            timeout=search("channels.timeout-ms", 15000) / 1000,
            min_rerank_score=search("evidence.min-rerank-score", 0.0),
            include_doc_name=enabled("rag.search.include-doc-name", True),
        )
        result._check()
        return result

    def _check(self) -> None:
        if self.recall_budget < self.top_k:
            raise ValueError(f"召回条数 {self.recall_budget} 小于最终条数 {self.top_k}")
        if 0 < self.candidate_limit < self.top_k:
            raise ValueError(f"精排候选上限 {self.candidate_limit} 小于最终条数 {self.top_k}")
        if self.min_rerank_score > 0 and not self.rerank:
            raise ValueError("证据闸门要读精排分，关闭精排时请把 rag.search.evidence.min-rerank-score 设为 0")
