"""草稿变成最终的块：编号，拼出用来算向量的文本。"""

from dataclasses import dataclass
from typing import Any

from ragent_ingest.chunking.draft import Draft
from ragent_ingest.text import has_text, strip


@dataclass(frozen=True)
class Chunk:
    index: int
    content: str
    embedding_text: str
    metadata: dict[str, Any]
    outline: tuple[str, ...] = ()


def assemble(drafts: list[Draft]) -> list[Chunk]:
    return [
        Chunk(index, draft.content, _embedding_text(draft), _metadata(draft), draft.outline)
        for index, draft in enumerate(drafts)
    ]


def _embedding_text(draft: Draft) -> str:
    """章节路径里正文没提到的那几级，加上正文。一节切成多块时，后面几块只能靠它知道自己属于哪一节。"""
    missing = 0
    while missing < len(draft.outline) and draft.outline[missing] not in draft.content:
        missing += 1
    parts = [" / ".join(draft.outline[:missing]), draft.effective_body]
    return "\n".join(strip(part) for part in parts if has_text(part))


def _metadata(draft: Draft) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    if draft.pictures:
        metadata["assets"] = [
            {key: value for key, value in (("url", picture.url), ("mime", picture.mime)) if has_text(value)}
            for picture in draft.pictures
        ]
    if has_text(draft.sheet):
        metadata["sheet_name"] = draft.sheet
    return metadata
