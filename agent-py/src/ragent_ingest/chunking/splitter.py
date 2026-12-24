"""切长文本，切点优先落在换行和句末。"""

import re

from ragent_ingest.text import SPACES, has_text

_CJK = r"(?![，；：！？（）])[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]"
# 中文词被换行拆开：商\n保通 → 商保通
_SOFT_BREAK = re.compile(rf"(?<=[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef])(?<![，；：！？（）])\n(?={_CJK})")
_URL_START = re.compile(r"https?://")
_URL_CHARS = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]*")
_GAP = re.compile(f"[{SPACES}]+")
_LIST_ITEM = re.compile(r"[ \t]*\d+[.）)]")
_SENTENCE_END = "。！？"


def split(text: str, max_chars: int, overlap_chars: int) -> list[str]:
    if not has_text(text):
        return []
    text = normalize(text)
    if len(text) <= max_chars:
        return [text]
    overlap = min(max(0, overlap_chars), max_chars - 1)
    pieces: list[str] = []
    start, last_end = 0, -1
    while start < len(text):
        target = min(start + max_chars, len(text))
        end = _boundary(text, start, target, overlap)
        # 退得太多会原地打转
        if end <= start or end <= last_end:
            end = target
        if has_text(piece := text[start:end]):
            pieces.append(piece)
        last_end = end
        if end >= len(text):
            break
        start = end - overlap if end - overlap > start else end
    return pieces


def _boundary(text: str, start: int, target: int, overlap: int) -> int:
    """往回找换行，再找中文句末，最后找英文句末。最多退一个重叠的距离，免得相邻两片大半重复。"""
    lookback = min(overlap, target - start)
    if lookback <= 0:
        return target
    low = max(start + 1, target - lookback - 1)
    if (at := text.rfind("\n", low, target)) >= 0:
        return at + 1
    if (at := max(text.rfind(mark, low, target) for mark in _SENTENCE_END)) >= 0:
        return at + 1
    for at in range(target - 1, low - 1, -1):
        # 英文点号后面要有空白才算句末，不然会切开网址
        if text[at] in ".!?" and (at + 1 >= len(text) or text[at + 1] in SPACES):
            return at + 1
    return target


def normalize(text: str) -> str:
    """去掉 \\r，接上被换行拆开的网址和中文词。"""
    text = text.replace("\r", "")
    out: list[str] = []
    at = 0
    while found := _URL_START.search(text, at):
        _join_words(text, at, found.start(), out)
        at = _copy_url(text, found.start(), out)
    _join_words(text, at, len(text), out)
    return "".join(out)


def _join_words(text: str, start: int, end: int, out: list[str]) -> None:
    for found in _SOFT_BREAK.finditer(text, start, end):
        out.append(text[start:found.start()])
        start = found.end()
    out.append(text[start:end])


def _copy_url(text: str, start: int, out: list[str]) -> int:
    """抄一段网址，返回抄到哪。"""
    while True:
        end = _URL_CHARS.match(text, start).end()
        out.append(text[start:end])
        if end == len(text):
            return end
        gap = _GAP.match(text, end)
        if not gap:
            # 紧跟着的中文之类，不属于网址
            out.append(text[end])
            return end + 1
        start = gap.end()
        # 只接同一段里的，空行是段落分隔
        if gap.group().count("\n") != 1 or start == len(text) or not _is_broken_url(text, end, start):
            out.append(gap.group())
            return start


def _is_broken_url(text: str, end: int, start: int) -> bool:
    if _LIST_ITEM.match(text, start):
        return False
    before, after = text[end - 1], text[start]
    return (before == "." and after.isalpha()) or before in "/?&=#%-_:" or after in "/?&=#"
