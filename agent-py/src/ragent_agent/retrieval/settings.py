"""检索参数。配错了直接启动失败，不静默忽略。"""

from dataclasses import dataclass

from ragent_agent.config import Settings
from ragent_agent.retrieval.intent import MIN_SCORE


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
        """都写成“满足才放行”，这样 nan 也通不过。"""
        def require(satisfied: bool, message: str) -> None:
            if not satisfied:
                raise ValueError(f"rag.search 配置有误：{message}")

        require(self.top_k > 0, f"最终条数 {self.top_k} 必须大于 0")
        require(self.recall_budget >= self.top_k, f"召回条数 {self.recall_budget} 小于最终条数 {self.top_k}")
        require(self.candidate_limit <= 0 or self.candidate_limit >= self.top_k,
                f"精排候选上限 {self.candidate_limit} 小于最终条数 {self.top_k}")
        require(self.min_intent_score >= MIN_SCORE,
                f"意图最低分 {self.min_intent_score} 低于意图识别自己的下限 {MIN_SCORE}，不会起作用")
        require(self.min_intent_score < self.confidence_threshold <= 1,
                f"置信阈值 {self.confidence_threshold} 必须大于意图最低分 {self.min_intent_score}，且不超过 1，"
                "否则“只查命中的库”和“改查全部库”总有一个永远走不到")
        require(self.supplement_ratio < 1, f"补充比例 {self.supplement_ratio} 必须小于 1，否则命中的库一条都分不到")
        require(self.min_rerank_score <= 1, f"精排最低分 {self.min_rerank_score} 不能超过 1，否则所有资料都会被丢掉")
        require(self.min_rerank_score <= 0 or self.rerank, "证据闸门要读精排分，关闭精排时请把 evidence.min-rerank-score 设为 0")
