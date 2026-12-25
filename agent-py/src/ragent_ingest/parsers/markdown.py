"""Markdown 和纯文本。MinerU 的结果也是 Markdown，图片规则略有不同，见 PageImages。"""

import re
from dataclasses import dataclass, field

from markdown_it import MarkdownIt
from markdown_it.common.utils import unescapeAll
from markdown_it.tree import SyntaxTreeNode

from ragent_ingest.parsers.blocks import (
    Block,
    CodeBlock,
    Heading,
    HtmlTable,
    ListBlock,
    Paragraph,
    Picture,
    Table,
)
from ragent_ingest.text import has_text, strip, trim

_IMAGE_MIME = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
    "svg": "image/svg+xml",
}
_HTML_TABLE = re.compile(r"<table", re.IGNORECASE)
_TABLE_TAG = re.compile(r"<(/?)table\b[^>]*>", re.IGNORECASE)


@dataclass(frozen=True)
class PageImages:
    """MinerU 结果包里的图片：包内路径 → 公开地址、识别出的描述。"""

    urls: dict[str, str]
    descriptions: dict[str, str] = field(default_factory=dict)

    def find(self, source: str) -> str | None:
        """Markdown 里的写法不固定，可能带 ./，也可能只有文件名对得上。"""
        path = source.removeprefix("./")
        if path in self.urls:
            return path
        name = path.rsplit("/", 1)[-1]
        return next((key for key in self.urls if key == name or key.endswith("/" + name)), None)

    def url(self, source: str) -> str:
        path = self.find(source)
        return source if path is None else self.urls[path]


def _build_parser() -> MarkdownIt:
    parser = MarkdownIt("commonmark", {"maxNesting": 100}).enable("table")
    # 地址保持作者的写法：不转义中文，也不因为协议特殊就当成普通文字
    parser.normalizeLink = lambda url: url
    parser.normalizeLinkText = lambda url: url
    parser.validateLink = lambda url: True
    return parser


_PARSER = _build_parser()


def parse_markdown(text: str, images: PageImages | None = None) -> list[Block]:
    return _Reader(images).read(SyntaxTreeNode(_PARSER.parse(text)))


class _Reader:
    def __init__(self, images: PageImages | None):
        self._images = images

    def read(self, node: SyntaxTreeNode) -> list[Block]:
        blocks: list[Block] = []
        for child in node.children:
            match child.type:
                case "heading":
                    blocks.append(Heading(int(child.tag[1:]), self._inline(child)))
                case "paragraph":
                    blocks += self._paragraph(child.children[0].children if child.children else [])
                case "fence":
                    blocks.append(CodeBlock(strip(unescapeAll(child.info)), child.content.removesuffix("\n")))
                case "code_block":
                    blocks.append(CodeBlock(None, child.content.removesuffix("\n")))
                case "bullet_list" | "ordered_list":
                    items = [trim(self._inline(item)) for item in child.children]
                    blocks.append(ListBlock(child.type == "ordered_list", items))
                case "table":
                    blocks.append(self._table(child))
                case "html_block":
                    if html := strip(child.content):
                        blocks += _split_tables(html) if _HTML_TABLE.match(html) else [Paragraph(html)]
                case "blockquote":
                    blocks += self.read(child)
        return blocks

    # ---------------------------------------------------------------- 段落和图片
    def _paragraph(self, nodes: list[SyntaxTreeNode]) -> list[Block]:
        blocks: list[Block] = []
        if self._images:
            # 段首的图片单独成块，剩下的文字（多半是图注）另起一段
            while nodes and (nodes[0].type == "image" or _is_blank(nodes[0])):
                if nodes[0].type == "image":
                    blocks.append(self._page_image(nodes[0]))
                nodes = nodes[1:]
        else:
            solid = [node for node in nodes if not _is_blank(node)]
            if len(solid) == 1 and solid[0].type == "image":
                return [self._linked_image(solid[0])]
        if text := "".join(map(self._text, nodes)):
            blocks.append(Paragraph(text))
        return blocks

    def _linked_image(self, node: SyntaxTreeNode) -> Picture:
        """作者写的外链或相对路径，没下载，也就没有描述。"""
        url = str(node.attrs["src"])
        title = node.attrs.get("title")
        mime = _IMAGE_MIME.get(url.lower().rpartition(".")[2])
        return Picture(url, mime, str(title) if title is not None else None, self._inline(node))

    def _page_image(self, node: SyntaxTreeNode) -> Picture:
        source = str(node.attrs["src"])
        url, caption = self._images.url(source), self._inline(node)
        mime = _IMAGE_MIME.get(url.lower().rpartition(".")[2], "application/octet-stream")
        return Picture(url, mime, caption, caption, self._images.descriptions.get(self._images.find(source) or ""))

    # ---------------------------------------------------------------- 表格
    def _table(self, node: SyntaxTreeNode) -> Table:
        rows = [[trim(self._inline(cell)) for cell in row.children] for part in node.children for row in part.children]
        return Table(rows[0], rows[1:])

    # ---------------------------------------------------------------- 行内
    def _inline(self, node: SyntaxTreeNode) -> str:
        return "".join(map(self._text, node.children or []))

    def _text(self, node: SyntaxTreeNode) -> str:
        match node.type:
            case "text":
                return node.content
            case "code_inline":
                return f"`{node.content}`"
            case "link":
                return f"[{self._inline(node)}]({node.attrs['href']})"
            case "image":
                source = str(node.attrs["src"])
                return f"![{self._inline(node)}]({self._images.url(source) if self._images else source})"
            case "softbreak" | "hardbreak":
                return "\n"
            case _:
                return self._inline(node)


def _split_tables(html: str) -> list[Block]:
    """表格后面紧跟着的话（“注：以上单价含税”）没空行时和表格算一块，要拆出来，否则按行重拼时就丢了。"""
    blocks: list[Block] = []
    depth = start = done = 0
    for tag in _TABLE_TAG.finditer(html):
        if not tag[1]:
            if depth == 0:
                if between := strip(html[done:tag.start()]):
                    blocks.append(Paragraph(between))
                start = tag.start()
            depth += 1
        elif depth:
            depth -= 1
            if depth == 0:
                blocks.append(HtmlTable(html[start:tag.end()]))
                done = tag.end()
    if rest := strip(html[start if depth else done:]):
        blocks.append(HtmlTable(rest) if depth else Paragraph(rest))
    return blocks


def _is_blank(node: SyntaxTreeNode) -> bool:
    return node.type in ("softbreak", "hardbreak") or (node.type == "text" and not has_text(node.content))
