"""把证据拼成给模型看的文本。按文档归组，同一文档内按原文顺序排。"""

import re
from collections.abc import Iterable, Mapping, Sequence

from ragent_agent.retrieval.types import Chunk

_GAP = "……"
_TAGS = re.compile(r"<(/?\s*(?:retrieval|rules|document|doc_name|task_state)\b[^<>]*)>", re.IGNORECASE)
_NUMBERS = re.compile(r"\[(E\d+)\]")


def render_evidence(
    chunks: Iterable[Chunk], rules: Sequence[str], *, include_doc_name: bool,
    labels: Mapping[str, str] | None = None, doc_labels: Mapping[str, str] | None = None,
) -> str:
    """labels 是分块 ID → 来源编号，doc_labels 是文档 ID → 文档编号。给了就标在原文前面，供引用和继续阅读。

    给了文档编号的，连同入库更新的日期一起标出来。
    """
    groups: dict[str, list[Chunk]] = {}
    seen = set()
    for chunk in chunks:
        # 多个子问题可能召回同一段，只出一次
        key = (chunk.doc_id or chunk.id, chunk.index, chunk.text)
        if key not in seen:
            seen.add(key)
            groups.setdefault(chunk.doc_id or f"chunk:{chunk.id}", []).append(chunk)
    parts = ["<retrieval>\n"]
    if rules:
        parts.append("<rules>\n" + "\n".join(rules) + "\n</rules>\n")
    parts += [_render_document(group, include_doc_name, labels or {}, doc_labels or {}) for group in groups.values()]
    return "".join(parts) + "</retrieval>"


def as_data(text: str) -> str:
    """原文里和系统标签、来源编号长得一样的转成全角，免得被当成系统写的。比对原话时两种写法都认。"""
    text = _TAGS.sub(lambda m: f"＜{m[1]}＞", text)
    return _NUMBERS.sub(r"［\1］", text)


def _render_document(
    group: list[Chunk], include_doc_name: bool, labels: Mapping[str, str], doc_labels: Mapping[str, str]
) -> str:
    ordered = sorted(group, key=lambda c: (c.index is None, c.index or 0))
    name = re.sub(r"[<>]", "", next((c.doc_name for c in group if c.doc_name and c.doc_name.strip()), "")).strip()
    doc_label = doc_labels.get(group[0].doc_id or "")
    updated = f' updated="{group[0].updated}"' if group[0].updated else ""
    lines = [f'<document id="{doc_label}"{updated}>' if doc_label else "<document>"]
    if include_doc_name and name:
        lines.append(f"<doc_name>{name}</doc_name>")
    previous: Chunk | None = None
    for chunk in ordered:
        # 中间有缺段就标出来，免得模型把不相连的两段当成连续的
        if previous and not (previous.index is not None and chunk.index == previous.index + 1):
            lines.append(_GAP)
        if label := labels.get(chunk.id):
            lines.append(f"[{label}]" + (f" 第 {chunk.index + 1} 段" if chunk.index is not None else ""))
        lines.append(as_data(chunk.text.strip()))
        previous = chunk
    return "\n".join([*lines, "</document>"]) + "\n"
