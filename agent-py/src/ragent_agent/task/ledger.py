"""来源登记簿：这个会话里真正看到过的原文和工具结果。

只有系统能往里写。模型的结论必须引用这里的编号，引用的原话要在登记的文本里找得到，所以编不出来源。
编号在整个会话里连续，历史回答里的 [E3] 始终指同一段。
"""

import re
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel

from ragent_agent.retrieval.types import Chunk

_TOOL_TEXT_MAX = 8000
_QUOTE_MIN = 2
# 比对原话时忽略排版：空白、Markdown 记号，以及中英文标点的差别
_LAYOUT = re.compile(r"[\s*#|>`_~\-]+")
_PUNCTUATION = str.maketrans("，。；：！？（）【】“”‘’", ",.;:!?()[]\"\"''")
_ELLIPSIS = re.compile(r"…+|\.{3,}")


class Source(BaseModel):
    id: str
    kind: Literal["passage", "tool"]
    # 文档名，或工具的展示名
    title: str
    # 早先任务里没被引用的只留位置，需要时按位置重新读
    text: str | None = None
    chunk_id: str | None = None
    doc_id: str | None = None
    index: int | None = None

    @property
    def place(self) -> str:
        if self.kind == "tool":
            return f"系统数据：{self.title}"
        return f"《{self.title}》" + (f"第 {self.index + 1} 段" if self.index is not None else "")

    @property
    def trace_item(self) -> tuple[str, float | None, str]:
        """原文用分块 ID 当身份，才能和检索环节对上。"""
        return self.chunk_id or self.id, None, f"{self.id} {self.place}"


class Ledger(BaseModel):
    sources: dict[str, Source] = {}
    # 文档编号 → 文档 ID。给模型看短编号，省得它抄错长数字
    documents: dict[str, str] = {}

    # ---------------------------------------------------------------- 登记
    def add_passages(self, chunks: Iterable[Chunk]) -> tuple[dict[str, str], list[str]]:
        """返回 (分块 ID → 来源编号, 其中第一次见到的编号)。"""
        known = {source.chunk_id: source for source in self.sources.values() if source.chunk_id}
        labels: dict[str, str] = {}
        fresh: list[str] = []
        for chunk in chunks:
            if chunk.id in labels:
                continue
            source = known.get(chunk.id)
            if source is None:
                source = Source(id=self._next(), kind="passage", title=chunk.doc_name or "未命名文档",
                                chunk_id=chunk.id, doc_id=chunk.doc_id, index=chunk.index)
                self.sources[source.id] = source
                fresh.append(source.id)
            source.text = chunk.text
            labels[chunk.id] = source.id
        return labels, fresh

    def add_result(self, title: str, text: str) -> tuple[str, bool]:
        """登记业务工具的结果。返回 (编号, 是不是新内容)。"""
        text = text[:_TOOL_TEXT_MAX]
        for source in self.sources.values():
            if source.kind == "tool" and source.title == title and source.text == text:
                return source.id, False
        source = Source(id=self._next(), kind="tool", title=title, text=text)
        self.sources[source.id] = source
        return source.id, True

    def label_document(self, doc_id: str) -> str:
        for label, known in self.documents.items():
            if known == doc_id:
                return label
        label = f"D{len(self.documents) + 1}"
        self.documents[label] = doc_id
        return label

    def forget_texts(self, keep: Iterable[str]) -> None:
        """新任务开始时，没被引用过的来源不再保存原文，免得会话状态越存越大。"""
        kept = set(keep)
        for source in self.sources.values():
            if source.id not in kept:
                source.text = None

    def _next(self) -> str:
        return f"E{len(self.sources) + 1}"

    # ---------------------------------------------------------------- 核对
    def check_quote(self, source_id: str, quote: str) -> str | None:
        """原话对得上返回 None，对不上返回原因。"""
        source = self.sources.get(source_id)
        if source is None:
            return f"没有编号为 {source_id} 的来源，只能引用实际看到过的编号"
        if source.text is None:
            again = "先用 read_knowledge 重新读一遍" if source.kind == "passage" else "先重新调用一次工具"
            return f"{source_id} 的内容已不在手边，{again}再引用"
        pieces = [plain for piece in _ELLIPSIS.split(quote) if (plain := _plain(piece))]
        if sum(map(len, pieces)) < _QUOTE_MIN:
            return f"引用 {source_id} 要给出原话"
        text = _plain(source.text)
        if missing := next((piece for piece in pieces if piece not in text), None):
            return f"{source_id} 里找不到这句原话：{missing[:40]}。照抄原文，不要改写或拼接"
        return None

    def excerpt(self, source_id: str, limit: int) -> str:
        source = self.sources.get(source_id)
        text = " ".join((source.text or "").split()) if source else ""
        return text if len(text) <= limit else text[:limit] + "…"


def _plain(text: str) -> str:
    return _LAYOUT.sub("", text.translate(_PUNCTUATION)).lower()
