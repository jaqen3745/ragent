"""把草稿装成块：一节整体不超容忍上限就放在一起，超了才在节内切。"""

from ragent_ingest.chunking.budget import Budget
from ragent_ingest.chunking.draft import Draft
from ragent_ingest.text import has_text

_SEPARATOR = "\n\n"
# 比目标的几分之一还小就不单独成块，太碎的块检索不到还占名额
_MIN_DIVISOR = 4


def pack(drafts: list[Draft], budget: Budget) -> list[Draft]:
    return _Packer(budget).pack(drafts) if len(drafts) > 1 else drafts


class _Packer:
    def __init__(self, budget: Budget):
        self._target = budget.max_chars
        self._limit = budget.tolerance_chars
        self._least = max(1, budget.max_chars // _MIN_DIVISOR)
        self._result: list[Draft] = []
        self._buffer: list[Draft] = []

    def pack(self, drafts: list[Draft]) -> list[Draft]:
        for section in _sections(drafts):
            size = _size(section)
            if size > self._limit:
                self._split_section(section)
                continue
            if self._buffer and self._should_break(size):
                self._flush()
            self._buffer += section
            if _size(self._buffer) > self._target:
                self._flush()
        self._flush()
        return self._result

    def _should_break(self, size: int) -> bool:
        current = _size(self._buffer)
        # 攒的还不够一块时，超过目标也接着装，不超过容忍上限就行
        return current + len(_SEPARATOR) + size > (self._limit if current < self._least else self._target)

    def _split_section(self, section: list[Draft]) -> None:
        """剩下的尾巴留在缓冲区，让它有机会和下一节合并。"""
        for draft in section:
            if draft.piece or draft.size >= self._target:
                lead_in = self._take_lead_in(draft)
                self._flush()
                self._result.append(_merge([*lead_in, draft]) if lead_in else draft)
                continue
            if self._buffer and _size(self._buffer) + len(_SEPARATOR) + draft.size > self._target:
                self._flush()
            self._buffer.append(draft)

    def _take_lead_in(self, target: Draft) -> list[Draft]:
        """表格、代码前面的说明文字跟着一起走，比如“金额单位为元”。"""
        taken, start = 0, len(self._buffer)
        while start > 0 and taken + len(_SEPARATOR) + self._buffer[start - 1].size <= self._target:
            start -= 1
            taken += len(_SEPARATOR) + self._buffer[start].size
        if start == len(self._buffer) or target.size + taken > self._limit:
            return []
        lead_in = self._buffer[start:]
        del self._buffer[start:]
        return lead_in

    def _flush(self) -> None:
        if not self._buffer:
            return
        packed = _merge(self._buffer) if len(self._buffer) > 1 else self._buffer[0]
        self._buffer = []
        if self._result and packed.size < self._least:
            previous = self._result[-1]
            if previous.size + len(_SEPARATOR) + packed.size <= self._limit:
                self._result[-1] = _merge([previous, packed])
                return
        self._result.append(packed)


def _sections(drafts: list[Draft]) -> list[list[Draft]]:
    sections: list[list[Draft]] = [[]]
    for draft in drafts:
        if draft.heading and sections[-1]:
            sections.append([])
        sections[-1].append(draft)
    return sections


def _size(drafts: list[Draft]) -> int:
    return sum(draft.size for draft in drafts) + len(_SEPARATOR) * (len(drafts) - 1)


def _merge(parts: list[Draft]) -> Draft:
    outline = parts[0].outline
    for part in parts:
        # 只取共同的章节，不然上一节的内容会算到这一节名下
        common = 0
        while common < min(len(outline), len(part.outline)) and outline[common] == part.outline[common]:
            common += 1
        outline = outline[:common]
    explicit = any(part.explicit_body for part in parts)
    return Draft(
        _join(part.content for part in parts),
        _join(part.effective_body for part in parts) if explicit else None,
        outline,
        tuple(picture for part in parts for picture in part.pictures),
        parts[0].sheet,
        heading=any(part.heading for part in parts),
    )


def _join(texts) -> str:
    return _SEPARATOR.join(text for text in texts if has_text(text))
