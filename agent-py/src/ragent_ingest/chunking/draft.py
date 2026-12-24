"""分块草稿：切分和合并时的中间形态。合并完才拼章节路径，先拼会重复好几遍。"""

from dataclasses import dataclass, replace

from ragent_ingest.parsers.blocks import Picture
from ragent_ingest.text import has_text


@dataclass(frozen=True)
class Draft:
    content: str
    # 用来算向量的正文，为空就用 content
    body: str | None = None
    outline: tuple[str, ...] = ()
    pictures: tuple[Picture, ...] = ()
    sheet: str | None = None
    # 是一个块被切开后的其中一片。怎么切由切它的人说了算，后面不能再并回去
    piece: bool = False
    # 含标题，用来分节
    heading: bool = False

    @property
    def explicit_body(self) -> bool:
        return has_text(self.body)

    @property
    def effective_body(self) -> str:
        return self.body if self.explicit_body else self.content

    @property
    def size(self) -> int:
        return len(self.content) if has_text(self.content) else 0


def as_pieces(drafts: list[Draft]) -> list[Draft]:
    """只有一片说明没切开。"""
    return [replace(draft, piece=True) for draft in drafts] if len(drafts) > 1 else drafts
