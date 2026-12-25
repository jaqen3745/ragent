"""每种块怎么切。撑得住容忍上限就整块保留；切也只切在行、表格行、列表项、句末。"""

import re

from ragent_ingest.chunking.budget import Budget
from ragent_ingest.chunking.draft import Draft, as_pieces
from ragent_ingest.chunking.splitter import split
from ragent_ingest.parsers.blocks import (
    Block,
    CodeBlock,
    Heading,
    HtmlTable,
    ListBlock,
    Paragraph,
    Picture,
    Table,
    mark,
)
from ragent_ingest.text import has_text, replace_breaks, strip

_ROW = re.compile(r"<tr\b[^>]*>.*?</tr>", re.IGNORECASE | re.DOTALL)
# 值为 1 的合并没有意义，MinerU 却每格都写，能把表撑大两三倍
_USELESS_SPAN = re.compile(r"\s+(?:colspan|rowspan)\s*=\s*[\"']?1[\"']?", re.IGNORECASE | re.ASCII)
_TABLE_END = "</table>"
_CAPTION = re.compile(r"<caption\b[^>]*>.*?</caption>", re.IGNORECASE | re.DOTALL)


def split_block(block: Block, outline: tuple[str, ...], budget: Budget) -> list[Draft]:
    match block:
        case Heading():
            return _heading(block, outline)
        case Paragraph():
            return as_pieces([Draft(piece, outline=outline) for piece in _paragraph(block, budget)])
        case Table():
            return _table(block, outline, budget)
        case HtmlTable():
            return as_pieces([Draft(html, outline=outline) for html in _html_table(block, budget)])
        case Picture():
            return [_picture(block, outline)]
        case CodeBlock():
            return as_pieces([
                Draft(f"```{block.language or ''}\n{code}\n```", code, outline) for code in _code(block, budget)
            ])
        case ListBlock():
            return as_pieces([Draft(text, outline=outline) for text in _list(block, budget)])


def _heading(block: Heading, outline: tuple[str, ...]) -> list[Draft]:
    if not has_text(block.text):
        return []
    text = strip(block.text)
    level = min(6, max(1, block.level))
    # 井号对向量没有意义
    return [Draft(f"{'#' * level} {text}", text, outline, sheet=block.sheet, heading=True)]


def _paragraph(block: Paragraph, budget: Budget) -> list[str]:
    pieces = split(block.text, budget.tolerance_chars, budget.overlap_chars)
    return split(block.text, budget.max_chars, budget.overlap_chars) if len(pieces) > 1 else pieces


def _code(block: CodeBlock, budget: Budget) -> list[str]:
    """按行切，一行再长也不从中间断开。"""
    if len(block.code) <= budget.tolerance_chars:
        return [block.code]
    segments: list[str] = []
    current = ""
    for line in block.code.split("\n"):
        if current and len(current) + 1 + len(line) > budget.max_chars:
            segments.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    return segments + [current] if current else segments or [block.code]


def _list(block: ListBlock, budget: Budget) -> list[str]:
    lines = [f"{mark(block, number)}{item}" for number, item in enumerate(block.items, 1)]
    if not lines:
        return []
    total = sum(len(line) + 1 for line in lines)
    limit = budget.tolerance_chars if total <= budget.tolerance_chars else budget.max_chars
    groups: list[list[str]] = [[]]
    cost = 0
    for line in lines:
        if groups[-1] and cost + len(line) + 1 > limit:
            groups.append([])
            cost = 0
        groups[-1].append(line)
        cost += len(line) + 1
    # 空项渲染出来是 "- "，照留
    return ["\n".join(group) for group in groups]


def _picture(block: Picture, outline: tuple[str, ...]) -> Draft:
    link = f"![{block.caption or block.alt or ''}]({block.url})"
    if not has_text(block.description):
        return Draft(link, None, outline, (block,))
    # 图片地址对向量是噪声
    description = strip(block.description)
    return Draft(f"{description}\n\n{link}", description, outline, (block,))


# ------------------------------------------------------------------ 表格
def _table(block: Table, outline: tuple[str, ...], budget: Budget) -> list[Draft]:
    if not block.headers and not block.rows:
        return []
    lines = [_key_values(block.headers, row) for row in block.rows]
    # 量的是“列名: 值”这一份，不含章节路径，不然标题深的章节会被切成一行一块
    total = sum(len(line) + 1 for line in lines if line) - 1
    fits = len(lines) <= budget.rows_per_chunk and total <= budget.tolerance_chars
    limit = budget.tolerance_chars if fits else budget.max_chars
    groups: list[list[int]] = [[]]
    cost = 0
    for index, line in enumerate(lines):
        if groups[-1] and (len(groups[-1]) >= budget.rows_per_chunk or cost + len(line) > limit):
            groups.append([])
            cost = 0
        groups[-1].append(index)
        cost += len(line)
    return as_pieces([
        Draft(_markdown_table(block.headers, [block.rows[i] for i in group]),
              "\n".join(lines[i] for i in group if lines[i]), outline, sheet=block.sheet)
        for group in groups
    ])


def _key_values(headers: list[str], row: list[str]) -> str:
    """表格靠位置对齐列名和值，向量模型看不懂，所以逐格带上列名。"""
    cells = []
    for index, value in enumerate(row):
        if value:
            key = headers[index] if index < len(headers) else ""
            cells.append((f"{replace_breaks(key, ' ')}: " if key else "") + replace_breaks(value, " "))
    return "; ".join(cells)


def _markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    return "\n".join([_markdown_row(headers), "|" + "---|" * len(headers), *map(_markdown_row, rows)])


def _markdown_row(cells: list[str]) -> str:
    return "|" + "".join(f" {replace_breaks(cell.replace('|', chr(92) + '|'), '<br>')} |" for cell in cells)


def _html_table(block: HtmlTable, budget: Budget) -> list[str]:
    """按 <tr> 切，每块重复表头。"""
    if not has_text(block.html):
        return []
    html = _USELESS_SPAN.sub("", block.html)
    rows = _ROW.findall(html)
    if len(rows) < 2:
        return [html]
    header, *rows = rows
    # 表题和表头一样，每块都带着
    opening = html[: html.index(">") + 1] + "".join(_CAPTION.findall(html))
    fits = len(rows) <= budget.rows_per_chunk and len(html) <= budget.tolerance_chars
    limit = budget.tolerance_chars if fits else budget.max_chars
    overhead = len(opening) + len(_TABLE_END) + len(header)
    groups: list[list[str]] = [[]]
    size = 0
    for row in rows:
        if groups[-1] and (len(groups[-1]) >= budget.rows_per_chunk or overhead + size + len(row) > limit):
            groups.append([])
            size = 0
        groups[-1].append(row)
        size += len(row)
    return [opening + header + "".join(group) + _TABLE_END for group in groups]
