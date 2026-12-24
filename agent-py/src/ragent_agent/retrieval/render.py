"""把证据拼成给主 Agent 看的文本。按文档归组，同一文档内按原文顺序排。"""

import re
from collections.abc import Iterable, Sequence

from ragent_agent.retrieval.types import Chunk

_GAP = "……"


def render_evidence(chunks: Iterable[Chunk], rules: Sequence[str], *, include_doc_name: bool) -> str:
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
    parts += [_render_document(group, include_doc_name) for group in groups.values()]
    return "".join(parts) + "</retrieval>"


def _render_document(group: list[Chunk], include_doc_name: bool) -> str:
    ordered = sorted(group, key=lambda c: (c.index is None, c.index or 0))
    name = re.sub(r"[<>]", "", next((c.doc_name for c in group if c.doc_name and c.doc_name.strip()), "")).strip()
    lines = ["<document>"]
    if include_doc_name and name:
        lines.append(f"<doc_name>{name}</doc_name>")
    previous: Chunk | None = None
    for chunk in ordered:
        # 中间有缺段就标出来，免得模型把不相连的两段当成连续的
        if previous and not (previous.index is not None and chunk.index == previous.index + 1):
            lines.append(_GAP)
        lines.append(chunk.text.strip())
        previous = chunk
    return "\n".join([*lines, "</document>"]) + "\n"
