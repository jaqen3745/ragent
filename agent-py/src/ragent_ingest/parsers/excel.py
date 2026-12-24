"""Excel：一张表一个表格，首行是表头。合并单元格填满，链接和删除线转成 Markdown 写法。

版面复杂的表（多层表头、跨页）走“复杂表格”档，由 MinerU 解析。
公式读文件里存好的计算结果，不自己算。
"""

import io
import re
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import openpyxl
import xlrd
from openpyxl.utils.datetime import CALENDAR_MAC_1904, to_excel

from ragent_agent.errors import ClientError
from ragent_ingest.parsers.blocks import Block, Heading, Table
from ragent_ingest.parsers.guard import check_zip
from ragent_ingest.parsers.number_format import format_number
from ragent_ingest.text import has_text, trim

# 100 万格大约占 700MB 内存
MAX_CELLS = 2_000_000
# 内置的 14 号日期格式随系统语言变，中文 Excel 显示成 2026/7/4
_SYSTEM_DATE = "yyyy/m/d"
_XLRD_ERRORS = xlrd.biffh.error_text_from_code
_UNCALCULATED = re.compile(rb"(?:</f>|<f[^>]*/>)\s*(?:<v\s*/>|<v></v>)?\s*</c>")


@dataclass
class _Sheet:
    name: str
    # 行号 → 列号 → 文字，只存非空的格
    cells: dict[int, dict[int, str]] = field(default_factory=dict)
    # 首行、末行、首列、末列，都含
    merged: list[tuple[int, int, int, int]] = field(default_factory=list)
    last_row: int = -1
    last_column: int = -1

    def put(self, row: int, column: int, text: str) -> None:
        self.last_row = max(self.last_row, row)
        self.last_column = max(self.last_column, column)
        if text:
            self.cells.setdefault(row, {})[column] = text


def parse_excel(data: bytes) -> tuple[list[Block], str]:
    """返回内容和要提醒用户的话。"""
    note = ""
    try:
        if data.startswith(b"PK"):
            if missing := _inspect_xlsx(data):
                note = f"有 {missing} 个公式没有保存计算结果，这些格子是空的；用 Excel 打开再保存一次即可"
            sheets = _read_xlsx(data)
        else:
            sheets = _read_xls(data)
        blocks: list[Block] = []
        for sheet in sheets:
            if table := _to_table(sheet):
                blocks += [Heading(1, sheet.name, sheet.name), table]
        return blocks, note
    except ClientError:
        raise
    except Exception as e:
        raise ClientError(f"Excel 文件打不开，可能已损坏或加了密码：{e}") from e


def _to_table(sheet: _Sheet) -> Table | None:
    _fill_merged(sheet)
    columns = sorted({column for row in sheet.cells.values() for column in row})
    if not columns:
        return None
    rows = [[row.get(column, "") for column in columns] for _, row in sorted(sheet.cells.items())]
    # 表头固定是第一行，哪怕它是空的
    headers = rows.pop(0) if 0 in sheet.cells else [""] * len(columns)
    return Table(headers, rows, sheet.name)


def _fill_merged(sheet: _Sheet) -> None:
    total = sum(map(len, sheet.cells.values()))
    for first_row, last_row, first_column, last_column in sheet.merged:
        text = sheet.cells.get(first_row, {}).get(first_column)
        if not text:
            continue
        last_row, last_column = min(last_row, sheet.last_row), min(last_column, sheet.last_column)
        total += (last_row - first_row + 1) * (last_column - first_column + 1)
        _check_cells(total)
        for row in range(first_row, last_row + 1):
            sheet.cells.setdefault(row, {}).update(dict.fromkeys(range(first_column, last_column + 1), text))


def _decorate(text: str, url: str | None, struck: bool) -> str:
    if has_text(url):
        text = f"[{text or url}]({url})"
    # 业务上常用删除线表示作废
    return f"~~{text}~~" if struck and text else text


def _check_cells(count: int) -> None:
    if count > MAX_CELLS:
        raise ClientError(f"表格太大，最多支持 {MAX_CELLS // 10000} 万个单元格")


# ------------------------------------------------------------------ xlsx
def _inspect_xlsx(data: bytes) -> int:
    """载入前先数一遍单元格，太大就不载入。返回没有存计算结果的公式有几个，程序生成、没用 Excel 保存过的文件会这样。"""
    archive = check_zip(zipfile.ZipFile(io.BytesIO(data)))
    cells = missing = 0
    for name in archive.namelist():
        if name.startswith("xl/worksheets/") and name.endswith(".xml"):
            content = archive.read(name)
            cells += content.count(b"<c ")
            missing += len(_UNCALCULATED.findall(content))
            _check_cells(cells)
    return missing


def _read_xlsx(data: bytes) -> Iterable[_Sheet]:
    book = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    date1904 = book.epoch == CALENDAR_MAC_1904
    for source in book.worksheets:
        if source.sheet_state != "visible":
            continue
        sheet = _Sheet(source.title)
        for row in source.iter_rows():
            for cell in row:
                link = getattr(cell, "hyperlink", None)
                if cell.value is None and link is None:
                    continue
                text = trim(_xlsx_text(cell, book.epoch, date1904))
                url = link and (link.target or None)
                sheet.put(cell.row - 1, cell.column - 1, _decorate(text, url, bool(cell.font and cell.font.strike)))
        sheet.merged = [
            (area.min_row - 1, area.max_row - 1, area.min_col - 1, area.max_col - 1) for area in source.merged_cells.ranges
        ]
        yield sheet


def _xlsx_text(cell, epoch: datetime, date1904: bool) -> str:
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).upper()
    if isinstance(value, (datetime, date, time, timedelta)):
        value = to_excel(value, epoch)
    if isinstance(value, (int, float)):
        fmt = _SYSTEM_DATE if cell.number_format == "mm-dd-yy" else cell.number_format
        return format_number(value, fmt, date1904=date1904)
    return str(value)


# ------------------------------------------------------------------ xls
def _read_xls(data: bytes) -> Iterable[_Sheet]:
    book = xlrd.open_workbook(file_contents=data, formatting_info=True, on_demand=True)
    count = 0
    for index in range(book.nsheets):
        source = book.sheet_by_index(index)
        if source.visibility:
            continue
        sheet = _Sheet(source.name)
        for row in range(source.nrows):
            for column in range(source.ncols):
                cell = source.cell(row, column)
                link = source.hyperlink_map.get((row, column))
                if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK) and link is None:
                    continue
                count += 1
                style = book.xf_list[cell.xf_index]
                text = trim(_xls_text(cell, book.format_map.get(style.format_key), book.datemode == 1))
                struck = bool(book.font_list[style.font_index].struck_out)
                sheet.put(row, column, _decorate(text, link and link.url_or_path, struck))
        _check_cells(count)
        sheet.merged = [(top, bottom - 1, left, right - 1) for top, bottom, left, right in source.merged_cells]
        yield sheet
        book.unload_sheet(index)


def _xls_text(cell, fmt, date1904: bool) -> str:
    match cell.ctype:
        case xlrd.XL_CELL_NUMBER | xlrd.XL_CELL_DATE:
            text = fmt.format_str if fmt else None
            return format_number(cell.value, _SYSTEM_DATE if fmt and fmt.format_key == 14 else text, date1904=date1904)
        case xlrd.XL_CELL_BOOLEAN:
            return "TRUE" if cell.value else "FALSE"
        case xlrd.XL_CELL_ERROR:
            return _XLRD_ERRORS.get(cell.value, "")
        case xlrd.XL_CELL_TEXT:
            return cell.value
    return ""
