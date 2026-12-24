"""解析结果：按原文顺序排列的块。所有解析器都产出这几种，分块只认它们。"""

from dataclasses import dataclass, field

from ragent_ingest.text import has_text, strip


@dataclass(frozen=True)
class Heading:
    level: int
    text: str
    # 来自 Excel 哪张表，只用来溯源
    sheet: str | None = None


@dataclass(frozen=True)
class Paragraph:
    """保留链接、图片和行内代码的标记，去掉加粗斜体。"""

    text: str


@dataclass(frozen=True)
class Table:
    headers: list[str]
    rows: list[list[str]]
    sheet: str | None = None


@dataclass(frozen=True)
class HtmlTable:
    """MinerU 给的表格。合并单元格展开成二维表会失真，所以留着 HTML。"""

    html: str


@dataclass(frozen=True)
class Picture:
    url: str
    mime: str | None
    caption: str | None = None
    alt: str | None = None
    # 图片识别的结果，没识别时为空
    description: str | None = None


@dataclass(frozen=True)
class CodeBlock:
    language: str | None
    code: str


@dataclass(frozen=True)
class ListBlock:
    ordered: bool
    items: list[str]


Block = Heading | Paragraph | Table | HtmlTable | Picture | CodeBlock | ListBlock


@dataclass(frozen=True)
class Asset:
    """要存进对象存储的图片，由 Java 上传。"""

    key: str
    mime: str
    data: bytes


@dataclass(frozen=True)
class Parsed:
    parser: str
    blocks: list[Block]
    assets: list[Asset] = field(default_factory=list)
    # 要提醒用户的事，写进这一步的说明
    note: str = ""


def render(blocks: list[Block]) -> str:
    """整篇拼成纯文本，整篇不分块和全文加工时用。"""
    parts = []
    for block in blocks:
        match block:
            case Heading():
                parts.append(f"{'#' * max(1, block.level)} {block.text}\n\n")
            case Paragraph():
                parts.append(f"{block.text}\n\n")
            case Table():
                parts.append("".join(" | ".join(row) + "\n" for row in [block.headers, *block.rows]) + "\n")
            case HtmlTable():
                parts.append(f"{block.html}\n\n")
            case Picture():
                if has_text(block.description):
                    parts.append(f"{strip(block.description)}\n\n")
                parts.append(f"![{block.caption or ''}]({block.url})\n\n")
            case CodeBlock():
                parts.append(f"```{block.language or ''}\n{block.code}\n```\n\n")
            case ListBlock():
                parts.append("".join(f"{mark(block, i)}{item}\n" for i, item in enumerate(block.items, 1)) + "\n")
    return "".join(parts)


def mark(block: ListBlock, number: int) -> str:
    return f"{number}. " if block.ordered else "- "
