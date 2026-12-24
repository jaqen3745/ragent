"""各种长度上限，都从上下文窗口的字符数推出来。算法和 Java 的 AgentMemoryProperties 一致，设置页按那边的显示。"""

from dataclasses import dataclass

from ragent_agent.config import Memory


@dataclass(frozen=True)
class MemoryLimits:
    trim_above: int
    compact_above: int
    keep_recent: int
    summary_max: int
    memory_max: int
    evictable: frozenset[str]
    summary_enabled: bool
    long_term_enabled: bool

    @classmethod
    def of(cls, settings: Memory) -> "MemoryLimits":
        window = settings.context_window_chars
        return cls(
            trim_above=window // 2,
            compact_above=window * 8 // 10,
            keep_recent=window * 2 // 10,
            summary_max=min(max(window // 10, 1500), 6000),
            memory_max=min(max(window // 200, 1500), 6000),
            evictable=frozenset(settings.evictable_tools),
            summary_enabled=settings.summary_enabled,
            long_term_enabled=settings.long_term_enabled,
        )
