"""一次运行的时间花在哪。从链路里算，不用另外埋点。"""

from collections.abc import Iterable

from ragent_agent.trace.recorder import RunTrace

MAIN, HELPER, EMBEDDING, RERANK, OTHER = "主模型", "辅助模型", "向量", "精排", "数据库和代码"
PARTS = (MAIN, HELPER, EMBEDDING, RERANK, OTHER)
_BY_PURPOSE = {"main": MAIN, "final_answer": MAIN, "embedding": EMBEDDING, "rerank": RERANK}


def breakdown(trace: RunTrace) -> dict[str, float]:
    """每一类占多少秒。并行的只算一份，几类同时在跑时算给排在前面的，加起来就是总时间。"""
    spans: dict[str, list[tuple[int, int]]] = {part: [] for part in PARTS}
    for step in trace.spans:
        if purpose := step.get("purpose"):
            spans[_BY_PURPOSE.get(purpose, HELPER)].append((step["at"], step["at"] + step["ms"]))
    counted: list[tuple[int, int]] = []
    result, before = {}, 0
    for part in PARTS[:-1]:
        counted += spans[part]
        total = _covered(counted)
        result[part], before = (total - before) / 1000, total
    result[OTHER] = max(trace.root["ms"] - before, 0) / 1000
    return result


def helper_tokens(trace: RunTrace) -> int:
    """主循环以外的对话模型用了多少 token，主要是核对。向量和精排便宜得多，不算在里面。"""
    return sum((step.get("inputTokens") or 0) + (step.get("outputTokens") or 0) for step in trace.spans
               if (purpose := step.get("purpose")) and purpose not in _BY_PURPOSE)


def _covered(ranges: Iterable[tuple[int, int]]) -> int:
    total, end = 0, 0
    for start, stop in sorted(ranges):
        total += max(stop - max(start, end), 0)
        end = max(end, stop)
    return total
