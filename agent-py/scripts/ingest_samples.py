"""生成入库测试样本，写进 tests/fixtures/ingest/。样本已经提交，只有要增加样本时才需要重跑。

要求装了 LibreOffice（转 xls、rtf、doc、ppt，并让公式带上计算结果）。用法：
    uv run --with openpyxl --with pillow python scripts/ingest_samples.py
"""

import gzip
import io
import json
import random
import shutil
import subprocess
import tempfile
import zipfile
from datetime import date, datetime, time, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "agent-py/tests/fixtures/ingest"
FILES = TARGET / "files"
SEED = 20261223


def convert(source: Path, target: str, name: str) -> None:
    """用 LibreOffice 转格式，target 是它的过滤器写法，例如 xls 或 rtf。"""
    with tempfile.TemporaryDirectory() as work:
        subprocess.run(
            ["soffice", f"-env:UserInstallation=file://{work}/profile", "--headless", "--convert-to", target,
             "--outdir", work, str(source)],
            check=True, capture_output=True, timeout=180,
        )
        shutil.copy(next(Path(work).glob(f"{source.stem}.{target.split(':')[0]}")), FILES / name)


# ------------------------------------------------------------------ 表格
def excel_values() -> Workbook:
    """各种单元格类型和数字格式。"""
    book = Workbook()
    sheet = book.active
    sheet.title = "格式"
    sheet.append(["说明", "值"])
    rows = [
        ("整数", 42, None), ("小数", 3.14159, None), ("浮点误差", 0.1 + 0.2, None), ("大整数", 123456789012, None),
        ("很大", 1.5e20, None), ("很小", 0.000001234, None), ("长小数", 1234567.891234, None),
        ("两位小数", 1234.5, "0.00"), ("千分位", 9876543.21, "#,##0.00"), ("千分位整数", 1234567, "#,##0"),
        ("百分比", 0.256, "0.00%"), ("整数百分比", 0.5, "0%"), ("人民币", 88.8, '"¥"#,##0.00'),
        ("负数括号", -1234.5, "#,##0.00_);(#,##0.00)"), ("红色负数", -5, "0;[Red]-0"), ("科学计数", 123456, "0.00E+00"),
        ("分数", 0.75, "# ?/?"), ("带单位", 12, '0"件"'), ("补零", 7, "0000"), ("文本格式", 100, "@"),
        ("日期", date(2026, 12, 23), "yyyy-mm-dd"), ("斜杠日期", date(2026, 1, 5), "yyyy/m/d"),
        ("中文日期", date(2026, 3, 8), 'yyyy"年"m"月"d"日"'), ("美式日期", date(2026, 7, 4), "mm-dd-yy"),
        ("日期时间", datetime(2026, 12, 23, 14, 5, 9), "yyyy-mm-dd hh:mm:ss"),
        ("短日期时间", datetime(2026, 12, 23, 9, 30), "m/d/yy h:mm"), ("时间", time(8, 5), "h:mm"),
        ("十二小时制", time(20, 15), "h:mm AM/PM"), ("累计小时", timedelta(hours=30, minutes=20), "[h]:mm"),
        ("布尔真", True, None), ("布尔假", False, None), ("前后空格", "  有空格  ", None),
        ("换行", "第一行\n第二行", None), ("竖线", "甲|乙", None), ("数字文本", "00123", None),
        ("零", 0, None), ("负数", -17.5, None), ("一位小数", 2.05, "0.0"), ("井号", 0.5, "#.##"),
    ]
    for label, value, fmt in rows:
        sheet.append([label, value])
        if fmt:
            sheet.cell(sheet.max_row, 2).number_format = fmt
    return book


def excel_layout() -> Workbook:
    """合并单元格、空行空列、隐藏表、链接、删除线、公式。"""
    book = Workbook()
    sheet = book.active
    sheet.title = "订单"
    sheet.append(["区域", "城市", None, "金额", "备注"])
    sheet.append(["华东", "上海", None, 120, "首单"])
    sheet.append([None, "杭州", None, 80, None])
    sheet.append([None, None, None, None, None])
    sheet.append(["华南", "广州", None, 60, "作废"])
    sheet.append(["合计", None, None, "=SUM(D2:D5)", '=IF(D6>200,"达标","未达标")'])
    sheet.merge_cells("A2:A3")
    sheet.merge_cells("A6:B6")
    sheet["B2"].hyperlink = "https://example.com/shanghai?a=1&b=2"
    sheet["E3"].hyperlink = "https://example.com/empty-text"
    for cell in sheet[5]:
        cell.font = Font(strike=True)
    formulas = book.create_sheet("公式")
    formulas.append(["名称", "结果"])
    for label, formula in [
        ("乘法", "=6*7"), ("除零", "=1/0"), ("拼接", '="A"&"-"&TEXT(5,"000")'), ("平均", "=AVERAGE(1,2,4)"),
        ("真假", "=1>2"), ("跨表", "=订单!D2*2"), ("日期", "=DATE(2026,5,1)"), ("查找", '=VLOOKUP("杭州",订单!B2:D5,3,FALSE)'),
    ]:
        formulas.append([label, formula])
    formulas["B8"].number_format = "yyyy-mm-dd"
    hidden = book.create_sheet("隐藏表")
    hidden.append(["不该出现", "机密"])
    hidden.sheet_state = "hidden"
    book.create_sheet("空表")
    only_header = book.create_sheet("只有表头")
    only_header.append(["甲", "乙", "丙"])
    return book


def excel_large() -> Workbook:
    rng = random.Random(SEED)
    book = Workbook()
    sheet = book.active
    sheet.title = "商品"
    sheet.append(["编号", "名称", "类目", "价格", "库存", "说明"])
    for index in range(1, 241):
        sheet.append([f"SKU{index:05d}", rng.choice(NOUNS) + rng.choice(NOUNS), rng.choice(["家电", "数码", "服饰"]),
                      round(rng.uniform(1, 9999), 2), rng.randint(0, 500), sentence(rng) * rng.randint(0, 3)])
    return book


# ------------------------------------------------------------------ 随机文本
NOUNS = ["商家", "订单", "退款", "发票", "库存", "物流", "保证金", "优惠券", "客服", "平台", "账单", "合同", "会员", "仓库",
         "质检", "报表", "权限", "流程", "接口", "系统"]
VERBS = ["提交", "审核", "处理", "取消", "查询", "同步", "生成", "确认", "驳回", "导出", "登记", "通知"]
WORDS = ["order", "refund", "API", "timeout", "v2.0", "Redis", "user", "status", "HTTP", "config", "3.14", "SKU-01"]
URLS = ["https://example.com/a/b?id=1&x=2", "http://docs.example.com/guide.html#part-3", "https://example.com/very/long/path"]


def sentence(rng: random.Random) -> str:
    parts = []
    for _ in range(rng.randint(2, 7)):
        parts.append(rng.choice(NOUNS) + rng.choice(["可以", "需要", "必须", "不能", "已经", ""]) + rng.choice(VERBS))
        if rng.random() < 0.25:
            parts.append(rng.choice([" ", ""]) + rng.choice(WORDS) + rng.choice([" ", ""]))
        if rng.random() < 0.3:
            parts.append(rng.choice(["，", "、", "；", "："]))
    return "".join(parts) + rng.choice(["。", "。", "。", "！", "？", ". ", "", "；"])


def inline(rng: random.Random) -> str:
    roll = rng.random()
    text = sentence(rng)
    if roll < 0.08:
        return f"**{text}**"
    if roll < 0.14:
        return f"*{rng.choice(NOUNS)}*{text}"
    if roll < 0.22:
        return f"`{rng.choice(WORDS)}`{text}"
    if roll < 0.32:
        return f"[{rng.choice(NOUNS)}]({rng.choice(URLS)}){text}"
    if roll < 0.38:
        return f"![{rng.choice(NOUNS)}](images/{rng.randint(1, 9)}.png)"
    if roll < 0.44:
        return f"{rng.choice(URLS)}{rng.choice([' ', chr(10), ''])}{text}"
    if roll < 0.48:
        return f"<b>{rng.choice(NOUNS)}</b>&amp;{text}"
    if roll < 0.52:
        return f"\\*{text}&nbsp;&lt;{rng.choice(WORDS)}&gt;"
    return text


def paragraph(rng: random.Random, longest: int = 40) -> str:
    out = []
    for _ in range(rng.choice([1, 2, 3, 5, 8, longest])):
        out.append(inline(rng))
        if rng.random() < 0.15:
            out.append(rng.choice(["\n", "  \n", "\\\n"]))
    return "".join(out).strip("\n")


def bullets(rng: random.Random) -> str:
    ordered, start = rng.random() < 0.4, rng.choice([1, 1, 3])
    lines = []
    for index in range(rng.choice([1, 3, 6, 18, 60])):
        mark = f"{start + index}." if ordered else rng.choice("--*") if rng.random() < 0.02 else "-"
        lines.append(f"{mark} {inline(rng).replace(chr(10), ' ')}")
        roll = rng.random()
        if roll < 0.06:
            lines.append(f"    - {rng.choice(NOUNS)}子项")
        elif roll < 0.09:
            lines.append(f"\n    {sentence(rng)}\n")
        elif roll < 0.11:
            lines.append(f"\n    ```\n    {rng.choice(WORDS)} = 1\n    ```\n")
    return "\n".join(lines)


def table(rng: random.Random) -> str:
    width = rng.randint(1, 6)

    def cells(count: int) -> str:
        texts = [rng.choice(["", rng.choice(NOUNS), rng.choice(WORDS), sentence(rng), r"a\|b", f"`{rng.choice(WORDS)}`",
                             f"**{rng.choice(NOUNS)}**"]) for _ in range(count)]
        return "| " + " | ".join(texts) + " |"

    lines = [cells(width), "|" + rng.choice(["---", ":--", "--:", ":-:", " --- "]) * 1 + "|" + "---|" * (width - 1)]
    lines += [cells(max(1, width + rng.choice([0, 0, 0, 0, -1, 1]))) for _ in range(rng.choice([0, 2, 6, 30, 90]))]
    return "\n".join(lines)


def html_table(rng: random.Random) -> str:
    span = rng.choice(["", ' colspan="1" rowspan="1"', ' colspan="2"'])
    rows = [f"<tr><td{span}>{rng.choice(NOUNS)}</td><td>{sentence(rng)}</td></tr>" for _ in range(rng.choice([1, 4, 20, 80]))]
    return f"<table{rng.choice(['', ' border=1'])}>{rng.choice(['', chr(10)])}" + "\n".join(rows) + "</table>"


def code(rng: random.Random) -> str:
    lines = [f"{' ' * rng.choice([0, 2, 4])}{rng.choice(WORDS)}({rng.randint(1, 999)}) # {rng.choice(NOUNS)}"
             for _ in range(rng.choice([1, 5, 30, 200]))]
    if rng.random() < 0.2:
        return "\n".join("    " + line for line in lines)
    return f"```{rng.choice(['', 'python', 'java', 'json title=x'])}\n" + "\n".join(lines) + "\n```"


def markdown(rng: random.Random) -> str:
    blocks = []
    for _ in range(rng.choice([1, 4, 10, 25, 60])):
        roll = rng.random()
        if roll < 0.28:
            title = rng.choice(NOUNS) + rng.choice(["说明", "规则", " & 流程", "（试行）", ""])
            blocks.append(rng.choice([f"{'#' * rng.randint(1, 6)} {title}", f"{'#' * rng.randint(1, 3)} {title}",
                                      f"## {title} ##", f"{title}\n{rng.choice(['===', '---'])}"]))
        elif roll < 0.62:
            blocks.append(paragraph(rng))
        elif roll < 0.74:
            blocks.append(bullets(rng))
        elif roll < 0.82:
            blocks.append(table(rng))
        elif roll < 0.86:
            blocks.append(html_table(rng))
        elif roll < 0.92:
            blocks.append(code(rng))
        elif roll < 0.95:
            blocks.append(f"![{rng.choice(NOUNS)}图](https://example.com/{rng.randint(1, 99)}.{rng.choice(['png', 'jpg', 'svg', 'bmp'])}"
                          + rng.choice([")", ' "图片标题")']))
        elif roll < 0.98:
            blocks.append("> " + paragraph(rng, 5).replace("\n", "\n> "))
        else:
            blocks.append(rng.choice(["---", "<div>片段</div>", "<!-- 注释 -->"]))
    return "\n\n".join(blocks) + rng.choice(["", "\n", "\n\n"])


def plain(rng: random.Random) -> str:
    lines = []
    for _ in range(rng.choice([1, 10, 60, 200])):
        roll = rng.random()
        if roll < 0.15:
            lines.append("")
        elif roll < 0.2:
            lines.append("    " + sentence(rng))
        elif roll < 0.25:
            lines.append(f"{rng.randint(1, 20)}、{sentence(rng)}")
        elif roll < 0.3:
            lines.append(rng.choice(URLS))
        else:
            lines.append("".join(sentence(rng) for _ in range(rng.choice([1, 1, 3, 12]))))
    text = rng.choice(["\n", "\n", "\r\n"]).join(lines)
    return text.replace("。", "").replace("！", "") if rng.random() < 0.2 else text


# ------------------------------------------------------------------ 其它格式
SYNTAX = """---
title: 前置信息
---

标题一
======

# 带 `代码` 和 [链接](https://example.com "标题") 的标题 #

段落第一行
第二行接着写，中文软换行。English soft
break here.  
硬换行之后。\\
反斜杠换行。

空格&nbsp;不换行，全角　空格，<https://example.com/auto>，裸链接 https://example.com/bare，mail@example.com

[引用链接][ref] 和 ![引用图][img]，脚注[^1]，~~删除线~~，***粗斜体***，__下划线粗体__，a_b_c。

[ref]: https://example.com/ref
[img]: https://example.com/img.png "图"

![](https://example.com/no-alt.png)

![独占一行](https://example.com/alone.gif)
![第二张](https://example.com/second.webp)

![图后有字](https://example.com/text.png) 后面的文字

- 一级
  - 二级
    - 三级
- 带段落

  第二段

  ```python
  print("列表里的代码")
  ```
- [ ] 待办
- [x] 完成

3. 从三开始
4. 第四

* 换符号的列表

> 引用第一行
> 引用第二行
>
> - 引用里的列表
>
> > 嵌套引用

紧跟段落的表
| a | b |
|---|---|
| 1 | 2 |

| 单列 |
|---|
| 1 |

a | b
--|--
1 | 2 | 3
4

| 含代码 | 含转义 |
|:--|--:|
| `x|y` | c\\|d |

<table><tr><th>名</th><th>值</th></tr><tr><td colspan="1">甲</td><td>1<br>2</td></tr></table>

<div>
<p>HTML 块</p>

</div>

行内 <b>HTML</b> 标签<br>换行 &copy; &#20013; &unknown;

    缩进代码
      保留缩进

~~~yaml title="x"
key: "`值`"
~~~

```
没有结束的代码块
"""

HTML = """<!DOCTYPE html>
<html lang="zh"><head><meta charset="{charset}"><title>售后说明</title>
<style>body {{ color: red }}</style><script>var hidden = "不该出现";</script></head>
<body><!-- 注释 -->
<nav><a href="/">首页</a> <a href="/help">帮助</a></nav>
<h1>退款&nbsp;规则</h1>
<p>签收后 <b>7 天</b>内可以申请，<a href="https://example.com/refund">点这里</a>查看。<br>逾期不受理 &amp; 不退运费。</p>
<ul><li>未拆封：全额退</li><li>已拆封：
  扣除折旧</li></ul>
<table><tr><th>类目</th><th>时限</th></tr><tr><td>家电</td><td>15 天</td></tr></table>
<pre>第一行
  第二行</pre>
<div>块一</div><div>块二</div>
<select><option>选项甲</option></select><textarea>文本框</textarea>
<noscript>请启用脚本</noscript>
</body></html>
"""

XML = """<?xml version="1.0" encoding="UTF-8"?>
<orders xmlns:x="urn:test"><!-- 注释 -->
  <order id="1"><name>空气炸锅</name><price>299</price></order>
  <x:order id="2"><name><![CDATA[蓝牙 & 音箱]]></name><price>199</price></x:order>
</orders>
"""

SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="320" height="120" viewBox="0 0 320 120">
<rect x="10" y="10" width="300" height="100" rx="12" fill="none" stroke="#333"/>
<text x="160" y="68" font-size="24" text-anchor="middle">退款流程图</text></svg>
"""

MINERU = """# 商家手册

第一段说明。

![](images/a.png)
图 1：退款流程

![流程图](./images/b.jpg) ![](images/a.png)

段落里有行内图 ![小图](images/a.png) 和文字 $E=mc^2$。

<table><tr><td colspan="1" rowspan="1">区域</td><td colspan="1" rowspan="1">金额</td></tr><tr><td rowspan="2">华东</td><td>1</td></tr><tr><td>2</td></tr></table>

<html><body><table><tr><td>带外壳的表</td></tr></table></body></html>

| 列一 | 列二 |
|---|---|
| 1 | ![](images/c.webp) |

- 第一项
- 第二项 ![](nested/deep/d.gif)

## 二级标题

$$
a^2 + b^2 = c^2
$$

![丢失的图](images/missing.png)

![外链](https://example.com/out.png)

```text
代码
```
"""


def picture(size: tuple[int, int], fmt: str, color: str) -> bytes:
    image = Image.new("RGB", size, "white")
    ImageDraw.Draw(image).rectangle((4, 4, size[0] - 5, size[1] - 5), outline=color, width=3)
    out = io.BytesIO()
    image.save(out, fmt)
    return out.getvalue()


def mineru_zip() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        def add(name: str, data: bytes | str) -> None:
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data)

        add("layout.json", "{}")
        add("full.md", MINERU)
        add("images/a.png", picture((40, 30), "PNG", "red"))
        add("images/b.jpg", picture((50, 30), "JPEG", "blue"))
        add("images/c.webp", picture((30, 30), "WEBP", "green"))
        add("nested/deep/d.gif", picture((20, 20), "GIF", "black"))
        add("images/unused.png", picture((60, 60), "PNG", "gray"))
    return out.getvalue()


def main() -> None:
    shutil.rmtree(TARGET / "files", ignore_errors=True)
    FILES.mkdir(parents=True)

    def text(name: str, content: str, encoding: str = "utf-8") -> None:
        (FILES / name).write_bytes(content.encode(encoding))

    with tempfile.TemporaryDirectory() as work:
        for name, book in [("values", excel_values()), ("layout", excel_layout()), ("large", excel_large())]:
            raw = Path(work) / f"excel-{name}.xlsx"
            book.save(raw)
            if name == "layout":
                shutil.copy(raw, FILES / "excel-layout-uncalculated.xlsx")
            # 过一遍 LibreOffice，公式才带计算结果
            convert(raw, "xlsx", raw.name)
            convert(raw, "xls", f"excel-{name}.xls")
        for name, source, targets in [
            ("office", HTML.format(charset="utf-8"), ["docx:MS Word 2007 XML", "doc", "rtf", "odt"]),
        ]:
            page = Path(work) / f"{name}.html"
            page.write_text(source, encoding="utf-8")
            for target in targets:
                if target != "odt":
                    convert_writer(page, target, f"{name}.{target.split(':')[0]}")
        slides = Path(work) / "slides.fodp"
        slides.write_text(FODP, encoding="utf-8")
        convert(slides, "pptx", "slides.pptx")
        convert(slides, "ppt", "slides.ppt")

    text("syntax.md", SYNTAX)
    text("bom.md", "\ufeff# 带 BOM 的标题\n\n正文。\n")
    text("gbk.md", "# 编码测试\n\n这是一份 GBK 编码的说明，商家提交订单后等待审核。\n", "gbk")
    text("gbk.txt", "这是一份 GBK 编码的说明。\n商家提交订单后等待审核，审核通过才能发货。\n", "gbk")
    text("emoji.md", "# 表情 😀\n\n" + "订单已发货🚚，请注意查收📦。" * 120 + "\n")
    text("crlf.md", "# 标题\r\n\r\n第一段\r\n第二行\r\n\r\n- 甲\r\n- 乙\r\n")
    text("blank.md", " \n\n\t\n")
    (FILES / "empty.txt").write_bytes(b"")
    rows = '编号,商品,说明\n1,空气炸锅,"大容量, 5L"\n2,"带""引号""","第一行\n第二行"\n3,短行\n4,多,一,列\n\n,,\n5,竖|线,结束'
    text("gbk.csv", rows, "gbk")
    text("utf16.csv", rows, "utf-16")
    text("bom.csv", "\ufeff" + rows.replace("\n", "\r\n"))
    text("semicolon.csv", "名称;价格\n甲;1\n乙;2\n")
    text("page.html", HTML.format(charset="utf-8"))
    text("gbk.html", HTML.format(charset="gbk").replace("&nbsp;", " "), "gbk")
    text("page.xhtml", '<?xml version="1.0" encoding="UTF-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml"><head><title>标题</title></head>'
         "<body><p>第一段</p><p>第二段</p></body></html>\n")
    text("orders.xml", XML)
    text("config.json", json.dumps({"名称": "比特严选", "items": [{"id": 1, "note": "a\nb"}], "ok": True}, ensure_ascii=False, indent=2))
    text("hand.rtf", r"{\rtf1\ansi\ansicpg936\deff0{\fonttbl{\f0 SimSun;}}\f0\fs24 \'cd\'cb\'bf\'ee\'b9\'e6\'d4\'f2\par "
         r"\b 7\b0  days \u36864?\u27454?\par\pard\line tab\tab end\par}", "ascii")
    text("chart.svg", SVG)
    (FILES / "photo.png").write_bytes(picture((120, 80), "PNG", "red"))
    (FILES / "photo.jpg").write_bytes(picture((120, 80), "JPEG", "blue"))
    (FILES / "photo.webp").write_bytes(picture((30, 20), "WEBP", "blue"))
    # 扩展名写错
    shutil.copy(FILES / "excel-layout.xlsx", FILES / "wrong-xlsx.txt")
    shutil.copy(FILES / "photo.png", FILES / "wrong-png.md")
    shutil.copy(FILES / "page.html", FILES / "wrong-html.txt")
    shutil.copy(FILES / "excel-layout.xls", FILES / "wrong-xls.csv")
    text("wrong-text.pdf", "其实是纯文本。\n")
    text("broken.xlsx", "PK\x03\x04 坏文件")
    text("no-extension", "没有扩展名的文本。\n")
    text("script.py", "print('hello')\n")
    (FILES / "mineru-result.zip").write_bytes(mineru_zip())

    rng = random.Random(SEED)
    cases = [{"name": f"random-{i:03d}.md", "text": markdown(rng)} for i in range(200)]
    cases += [{"name": f"random-{i:03d}.txt", "text": plain(rng)} for i in range(200, 300)]
    raw = json.dumps(cases, ensure_ascii=False).encode()
    (TARGET / "random.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    print(f"文件 {len(list(FILES.iterdir()))} 个，随机样本 {len(cases)} 份，共 {len(raw) // 1024} KB")


def convert_writer(page: Path, target: str, name: str) -> None:
    """网页要先用文字处理组件打开，不然会按网页编辑器导出。"""
    with tempfile.TemporaryDirectory() as work:
        subprocess.run(
            ["soffice", f"-env:UserInstallation=file://{work}/profile", "--headless", "--infilter=HTML (StarWriter)",
             "--convert-to", target, "--outdir", work, str(page)],
            check=True, capture_output=True, timeout=180,
        )
        shutil.copy(next(Path(work).glob(f"{page.stem}.{target.split(':')[0]}")), FILES / name)


FODP = """<?xml version="1.0" encoding="UTF-8"?>
<office:document xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" office:version="1.3"
 office:mimetype="application/vnd.oasis.opendocument.presentation"><office:body><office:presentation>
<draw:page draw:name="1"><draw:frame svg:width="10cm" svg:height="3cm" svg:x="1cm" svg:y="1cm"><draw:text-box>
<text:p>商家培训</text:p></draw:text-box></draw:frame></draw:page></office:presentation></office:body></office:document>
"""

if __name__ == "__main__":
    main()
