"""回答里的引用。编号由模型写，真假由系统定：指向不存在来源的编号直接去掉，来源清单由登记簿生成。"""

import re
from collections.abc import Callable, Sequence

from ragent_agent.task.ledger import Ledger
from ragent_agent.task.state import TaskState

_CITATION = re.compile(r"[\[【]\s*(E\d+(?:\s*[,，、]\s*E\d+)*)\s*[\]】]")
# 流式输出时停在半截的引用，等后面的字到了再判断
_UNFINISHED = re.compile(r"[\[【]\s*(?:E[E\d\s,，、]*)?$")
_UNFINISHED_MAX = 80
_EXCERPT_MAX = 80
SOURCES_TITLE = "\n\n**依据**\n\n"


class CitationFilter:
    def __init__(self, knows: Callable[[str], bool]):
        self._knows = knows
        self._held = ""
        self.cited: list[str] = []
        # 去掉了的假编号
        self.dropped: list[str] = []

    def feed(self, text: str) -> str:
        """返回现在就能发出去的部分。"""
        text, self._held = self._held + text, ""
        tail = _UNFINISHED.search(text)
        if tail and len(text) - tail.start() <= _UNFINISHED_MAX:
            text, self._held = text[: tail.start()], text[tail.start():]
        return _CITATION.sub(self._check, text)

    def flush(self) -> str:
        """后面不会再有字了，把扣着的原样放出来。"""
        text, self._held = self._held, ""
        return text

    def _check(self, match: re.Match[str]) -> str:
        ids = re.findall(r"E\d+", match[1])
        known = [source for source in ids if self._knows(source)]
        self.dropped += [source for source in ids if source not in known and source not in self.dropped]
        self.cited += [source for source in known if source not in self.cited]
        return "".join(f"[{source}]" for source in known)


def render_sources(cited: Sequence[str], ledger: Ledger, state: TaskState | None = None) -> str:
    """附在回答后面的来源清单：出自哪份资料的第几段，原话是什么。"""
    if not cited:
        return ""
    quotes: dict[str, str] = {}
    for claim in state.claims.values() if state else ():
        for quote in (*claim.support, *claim.against):
            if quote.counts:
                quotes.setdefault(quote.source, quote.quote)
    lines = []
    for source_id in sorted(cited, key=lambda i: int(i[1:])):
        source = ledger.sources[source_id]
        line = f"- [{source_id}] {source.place}"
        # 工具结果里可能有内部字段，只写出处
        if source.kind == "passage":
            excerpt = " ".join(quotes.get(source_id, "").split()) or ledger.excerpt(source_id, _EXCERPT_MAX)
            line += f"：“{_plain(excerpt)}”" if excerpt else ""
        lines.append(line)
    return SOURCES_TITLE + "\n".join(lines)


def _plain(text: str) -> str:
    """原话里的 Markdown 记号会打乱清单的排版。"""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return re.sub(r"[|#*`>]+", " ", text).strip()[: _EXCERPT_MAX * 2]
