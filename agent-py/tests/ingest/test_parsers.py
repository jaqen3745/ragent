"""基线里没有的情况：数字格式、编码、MinerU 出错、解压炸弹。"""

import io
import struct
import zipfile

import httpx
import pytest

from ragent_agent.config import MineruSettings
from ragent_agent.errors import AppError
from ragent_ingest.chunking import Budget, chunk
from ragent_ingest.parsers import excel, guard
from ragent_ingest.parsers.blocks import HtmlTable, ListBlock, Paragraph, Picture, Table
from ragent_ingest.parsers.encoding import decode
from ragent_ingest.parsers.excel import parse_excel
from ragent_ingest.parsers.image import rasterize
from ragent_ingest.parsers.markdown import parse_markdown
from ragent_ingest.parsers.mineru import Mineru
from ragent_ingest.parsers.number_format import format_number
from ragent_ingest.parsers.registry import Parsers, Source
from ragent_ingest.parsers.web import parse_html, parse_xml
from tests.ingest.baseline import FILES
from tests.ingest.fakes import FakeMineru, describe


@pytest.mark.parametrize(("value", "fmt", "expected"), [
    (202612230001, "General", "202612230001"),
    (0.1 + 0.2, None, "0.3"),
    (99.995, "0.00", "100.00"),
    (-3, "0;[Red](0)", "(3)"),
    (0, '0.00;-0.00;"无"', "无"),
    (1234567, "#,##0,", "1,235"),
    (0.5, "0.0%", "50.0%"),
    (1500, '[$¥-804]#,##0.00', "¥1,500.00"),
    (1500, '_-"$"* #,##0.00_-', "$1,500.00"),
    (2.5, "# ?/?", "2 1/2"),
    (46379.75, "yyyy-mm-dd hh:mm", "2026-12-23 18:00"),
    (46379.75, 'yyyy"年"m"月"d"日" 上午/下午h"时"', "2026年12月23日 下午6时"),
    (46379, "[$-804]yyyy\\-mm", "2026-12"),
    (0.75, "h:mm", "18:00"),
    (1.5, "[h]:mm:ss", "36:00:00"),
    (1e20, "0", "100000000000000000000"),
    (7, "看不懂的格式", "看不懂的格式"),
])
def test_number_formats(value, fmt, expected):
    assert format_number(value, fmt) == expected


def test_dates_from_the_1904_calendar():
    assert format_number(44917, "yyyy-mm-dd", date1904=True) == "2026-12-23"


@pytest.mark.parametrize(("text", "encoding"), [
    ("商家提交订单后等待审核。", "gbk"), ("商家提交订单后等待审核。", "utf-16"), ("商家提交订单后等待审核。", "utf-8-sig"),
    ("短", "gbk"), ("訂單已經送出，請等候審核結果通知。", "big5"), ("plain ascii", "ascii"),
])
def test_guesses_the_encoding(text, encoding):
    assert decode(text.encode(encoding)) == text


def test_one_bad_byte_does_not_spoil_a_utf8_file():
    data = ("商家提交订单。\n" * 50).encode() + b"\xff" + "结尾".encode()
    assert decode(data).startswith("商家提交订单。") and decode(data).endswith("结尾")


def test_table_right_after_a_paragraph():
    assert parse_markdown("说明\n| a | b |\n|---|---|\n| 1 | 2 |") == [Paragraph("说明"), Table(["a", "b"], [["1", "2"]])]


def test_deep_html_and_xml_entities():
    assert parse_html(b"<div>" * 1000 + "深处".encode() + b"</div>" * 1000)[0] == Paragraph("深处")
    xml = b'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a><b>&x;</b><c>1</c></a>'
    assert "root" not in str(parse_xml(xml))


@pytest.mark.parametrize("data", [
    '<meta charset="gb2312"><p>囍字不在 GB2312 里</p>'.encode("gb18030"), '<meta charset="utf8mb4"><p>囍字不在 GB2312 里</p>'.encode(),
    "\ufeff<p>囍字不在 GB2312 里</p>".encode(),
])
def test_html_encoding(data):
    assert parse_html(data) == [Paragraph("囍字不在 GB2312 里")]


@pytest.mark.parametrize(("parse", "data"), [
    (parse_html, "<ul><li>全额退</li><li>扣除折旧</li></ul>第一行<br>第二行<table><tr><td>家电</td></tr><tr><td>数码</td></tr></table>"),
    (parse_xml, "<a>\n<b>全额退</b>\n<b>扣除折旧</b>\n<b>第一行</b>\n<b>第二行</b>\n<b>家电</b>\n<b>数码</b></a>"),
])
def test_lines_do_not_stick_together(parse, data):
    budget = Budget(max_chars=300, overlap_chars=0, rows_per_chunk=5)
    assert chunk(parse(data.encode()), budget)[0].content == "全额退\n\n扣除折旧\n\n第一行\n\n第二行\n\n家电\n\n数码"


@pytest.mark.parametrize("font", ['', 'font-family="没有这种字体"', 'style="font-family:Arial"'])
def test_svg_text_is_drawn_whatever_font_it_asks_for(font):
    def draw(text: str) -> bytes:
        return rasterize(f'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="60"><text x="9" y="40" {font}>{text}</text></svg>'.encode())

    assert draw("退款流程") != draw("")


def test_svg_size_is_limited():
    huge = b'<svg xmlns="http://www.w3.org/2000/svg" width="90000" height="90000"><rect width="9" height="9"/></svg>'
    # PNG 的宽高
    assert struct.unpack(">II", rasterize(huge)[16:24]) == (1600, 1600)


def test_uncalculated_formulas_are_reported():
    blocks, note = parse_excel((FILES / "excel-layout-uncalculated.xlsx").read_bytes())
    assert blocks and note.startswith("有 10 个公式")
    assert parse_excel((FILES / "excel-layout.xlsx").read_bytes())[1] == ""


def test_refuses_too_many_cells(monkeypatch):
    monkeypatch.setattr(excel, "MAX_CELLS", 1000)
    for name in ("excel-large.xlsx", "excel-large.xls"):
        with pytest.raises(AppError, match="表格太大"):
            parse_excel((FILES / name).read_bytes())


def test_refuses_a_zip_bomb(monkeypatch):
    monkeypatch.setattr(guard, "MAX_UNZIPPED_BYTES", 10_000)
    with pytest.raises(AppError, match="解压后太大"):
        parse_excel((FILES / "excel-large.xlsx").read_bytes())


# ------------------------------------------------------------------ MinerU
def cloud(server: FakeMineru, **changes) -> Mineru:
    settings = {"api_url": "http://mineru.test/api/v4", "api_key": "k", "poll_interval_seconds": 0} | changes
    return Mineru(MineruSettings(**settings), server.client())


async def convert(server: FakeMineru, describer=describe, **changes):
    source = Source("a.pdf", "application/pdf", b"%PDF", "1", "http://assets/")
    return await Parsers(cloud(server, **changes), describer).parse(source)


async def test_mineru_survives_a_failed_poll():
    done = {"state": "done", "full_zip_url": "http://mineru.test/result.zip"}
    parsed = await convert(FakeMineru(states=[httpx.Response(502), {"state": "running"}, done]))
    assert len(parsed.assets) == 5 and not parsed.note


async def test_mineru_images_that_cannot_be_described():
    async def broken(data: bytes, mime: str) -> str:
        raise RuntimeError("模型挂了")

    parsed = await convert(FakeMineru(), broken)
    assert parsed.note == "5 张图片没有识别出内容"
    assert all(block.description is None for block in parsed.blocks if isinstance(block, Picture))
    assert any(isinstance(block, HtmlTable) for block in parsed.blocks) and any(isinstance(block, ListBlock) for block in parsed.blocks)


@pytest.mark.parametrize(("replies", "message"), [
    ({"apply": {"code": 401, "msg": "token 无效"}}, "token 无效"),
    ({"apply": {"code": 0, "data": {}}}, "没有返回上传地址"),
    ({"upload": 403}, "HTTP 403"),
    ({"states": [{"state": "failed", "err_msg": "页数超限"}]}, "页数超限"),
    ({"states": [{"state": "running"}]}, "没有完成"),
    ({"zip": b"not a zip"}, "已损坏"),
])
async def test_mineru_failures_say_why(replies, message):
    with pytest.raises(AppError, match=message):
        await convert(FakeMineru(**replies), poll_interval_seconds=0.01, timeout_seconds=1)


async def test_mineru_result_without_markdown():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("a.json", "{}")
    with pytest.raises(AppError, match="没有 Markdown"):
        await convert(FakeMineru(zip=out.getvalue()))


def test_words_right_after_an_html_table_are_kept():
    table = "<table><caption>住宿标准</caption><tr><th>城市</th><th>单价</th></tr><tr><td>上海</td><td>500</td></tr></table>"
    blocks = parse_markdown(f"{table}\n注：以上单价含税\n{table}\n单位：元/晚")
    assert [type(block) for block in blocks] == [HtmlTable, Paragraph, HtmlTable, Paragraph]
    assert (blocks[1].text, blocks[3].text) == ("注：以上单价含税", "单位：元/晚")
    pieces = [piece.content for piece in chunk(blocks, Budget(max_chars=300, overlap_chars=0, rows_per_chunk=5))]
    text = "\n".join(pieces)
    assert "以上单价含税" in text and "单位：元/晚" in text and "住宿标准" in text
