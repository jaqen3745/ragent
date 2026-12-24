"""网页、XML、RTF、JSON 等，只取文字，按空行分段。

有结构的格式，每一行都单独成段：分块时会把“中文、换行、中文”当成软换行接上，两个列表项会粘在一起。
"""

import codecs
import re

from lxml import etree, html
from striprtf.striprtf import rtf_to_text

from ragent_agent.errors import ClientError
from ragent_ingest.parsers.blocks import Block, Paragraph
from ragent_ingest.parsers.encoding import decode, detect
from ragent_ingest.text import paragraphs

_META_CHARSET = re.compile(rb"<meta[^>]+charset\s*=\s*[\"']?([\w-]+)", re.IGNORECASE)
_WHITESPACE = re.compile(r"[ \t\r\n\f]+")
_SKIPPED = {"script", "style", "head", "template"}
# 这些标签前后要分段。展开时先用控制字符占位，免得和 <pre> 里的换行混在一起
_BREAK = "\1"
_GAPS = re.compile(rf"[ \t]*{_BREAK}[ \t{_BREAK}]*")
_BLOCK_TAGS = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl", "dt", "dd", "table", "caption", "tr", "pre", "br",
    "hr", "blockquote", "section", "article", "header", "footer", "main", "nav", "aside", "figure", "figcaption", "address",
    "form", "fieldset", "select", "option", "textarea", "noscript",
}
_ANSI_CODEPAGE = re.compile(rb"\\ansicpg(\d+)")


def parse_text(data: bytes) -> list[Block]:
    return _blocks(decode(data))


def parse_html(data: bytes) -> list[Block]:
    try:
        root = html.document_fromstring(data, parser=html.HTMLParser(encoding=_html_encoding(data), huge_tree=True))
    except (etree.ParserError, etree.XMLSyntaxError):
        # 空页面
        return []
    body = root.find("body")
    return _blocks(_GAPS.sub("\n\n", _flatten(root if body is None else body)))


def _html_encoding(data: bytes) -> str:
    """先信网页自己写的，没写或者写错了再探测。"""
    declared = _META_CHARSET.search(data[:4096])
    try:
        encoding = codecs.lookup(declared.group(1).decode()).name if declared else detect(data)
    except LookupError:
        encoding = detect(data)
    # GB18030 是 GBK 和 GB2312 的超集，网页常把前者写成后两种
    return "gb18030" if encoding in ("gbk", "gb2312") else encoding.removesuffix("-sig")


def _flatten(root) -> str:
    """展开成文字。用栈而不是递归，网页可能嵌套几千层。"""
    parts: list[str] = []
    # 节点、是否保留空白、是不是第二次遇到（子节点都处理完了）
    stack = [(root, False, False)]
    while stack:
        node, keep, closing = stack.pop()
        tag = node.tag if isinstance(node.tag, str) else None
        gap = _BREAK if tag in _BLOCK_TAGS else ""
        if tag and tag not in _SKIPPED:
            if not closing:
                inner = keep or tag in ("pre", "textarea")
                parts += [gap, _squeeze(node.text, inner)]
                stack.append((node, keep, True))
                stack += [(child, inner, False) for child in reversed(node)]
                continue
            parts.append("\t" if tag in ("td", "th") else gap)
        if node is not root:
            parts.append(_squeeze(node.tail, keep))
    return "".join(parts)


def _squeeze(text: str | None, keep: bool) -> str:
    return "" if not text else text if keep else _WHITESPACE.sub(" ", text)


def parse_xml(data: bytes) -> list[Block]:
    # 不展开外部实体，不联网
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, remove_comments=True, remove_pis=True)
    try:
        root = etree.fromstring(data, parser)
    except etree.XMLSyntaxError as e:
        raise ClientError(f"XML 格式不正确：{e}") from e
    parts: list[str] = []
    for _, node in etree.iterwalk(root, events=("end",)):
        # 同一行里相邻元素的文字用空格隔开
        parts.append((node.text or "") if not len(node) else "")
        parts.append(" " + (node.tail or ""))
    return _blocks(re.sub(r"\s*\n\s*", "\n\n", re.sub(r"[ \t]+", " ", "".join(parts))))


def parse_rtf(data: bytes) -> list[Block]:
    codepage = _ANSI_CODEPAGE.search(data[:4096])
    encoding = f"cp{codepage.group(1).decode()}" if codepage else "cp1252"
    try:
        text = rtf_to_text(data.decode("latin-1"), encoding=encoding, errors="replace")
    except (LookupError, ValueError) as e:
        raise ClientError(f"RTF 文件打不开：{e}") from e
    return _blocks(text.replace("\xa0", " ").replace("\n", "\n\n"))


def _blocks(text: str) -> list[Block]:
    return [Paragraph(part) for part in paragraphs(text)]
