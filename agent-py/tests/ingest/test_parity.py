"""和 Java 版录下的结果逐条对比。有意改掉的地方都列在 KNOWN 里，写明原因。"""

import json
import re

import pytest

from ragent_agent.config import MineruSettings
from ragent_ingest.chunking import chunk
from ragent_ingest.parsers.markdown import parse_markdown
from ragent_ingest.parsers.mineru import Mineru
from ragent_ingest.parsers.registry import Parsers, Source, route
from tests.ingest.baseline import BUDGETS, ROOT, block_dict, chunk_dict, digest, load
from tests.ingest.fakes import FakeMineru, asset_name, describe

CASES = [(path, profile) for path, item in load("java/files.json.gz").items() for profile in ("fast", "fidelity") if profile in item]

KNOWN = {
    "bom.md": "Java 不去 BOM，第一行标题认不出来",
    "gbk.md": "Java 固定按 UTF-8 读，GBK 会乱码",
    "gbk.txt": "同上",
    "excel-values.xlsx": "Java 把 12 位以上的整数显示成 1.23457E+11，中文日期里多出反斜杠",
    "excel-values.xls": "同上",
    "excel-layout-uncalculated.xlsx": "公式读存好的结果，不自己算",
    "syntax.md": "紧跟在段落后面的表格，Java 认不出来",
    "薪资与福利政策.md": "引用里的嵌套列表，Java 会漏出 > 和 - 标记",
    "office.rtf": "列表符号和表格分隔符 Java 会丢掉",
}
# 有意不同的文件里，这些块变了，其余的必须还和 Java 一样
CHANGED = {
    "bom.md": 1, "gbk.md": 2, "gbk.txt": 1, "excel-values.xlsx": 1, "excel-values.xls": 1, "excel-layout-uncalculated.xlsx": 2,
    "syntax.md": 1, "薪资与福利政策.md": 1,
}
JAVA_NAMES = {"Excel": "ExcelPoi", "Html": "Tika", "Xml": "Tika", "Rtf": "Tika", "Text": "Tika"}


def build_parsers() -> tuple[Parsers, FakeMineru]:
    server = FakeMineru()
    settings = MineruSettings(api_url="http://mineru.test/api/v4", api_key="test-key", poll_interval_seconds=0)
    return Parsers(Mineru(settings, server.client()), describe), server


@pytest.fixture(autouse=True)
def fixed_asset_names(monkeypatch):
    asset_name(monkeypatch)


@pytest.mark.parametrize(("path", "profile"), CASES, ids=[f"{path.rsplit('/', 1)[-1]}-{profile}" for path, profile in CASES])
async def test_file_matches_java(path: str, profile: str):
    recorded = load("java/files.json.gz")[path]
    expected, name = recorded[profile], path.rsplit("/", 1)[-1]
    parsers, _ = build_parsers()
    source = Source(name, recorded["mime"], (ROOT / path).read_bytes(), "doc-1", "http://assets.test/bucket/")
    if "error" in expected:
        with pytest.raises(Exception, match="打不开"):
            await parsers.parse(source, profile)
        return
    parsed = await parsers.parse(source, profile)
    assert JAVA_NAMES.get(parsed.parser, parsed.parser) == expected["parser"]
    blocks = [block_dict(block) for block in parsed.blocks]
    if expected["parser"] == "Tika":
        same_words(name, blocks, expected["blocks"])
        return
    if name in KNOWN and profile == "fast":
        kept = [block for block in expected["blocks"] if block in blocks]
        assert len(expected["blocks"]) - len(kept) == CHANGED[name], KNOWN[name]
        return
    # SVG 两边渲染出来的图片字节不同，文件名是按字节算的
    assert strip_svg(name, blocks) == strip_svg(name, expected["blocks"])
    if name == "emoji.md":
        # 表情符号 Java 算两个字，切分点会差几个字
        return
    for label, budget in BUDGETS.items():
        chunks = [chunk_dict(item, name) for item in chunk(parsed.blocks, budget)]
        assert strip_svg(name, chunks) == strip_svg(name, expected["chunks"][label]), label


def same_words(name: str, blocks: list[dict], expected: list[dict]) -> None:
    """网页、XML 这些只比文字，空白和分段不比。"""
    def words(items: list[dict]) -> str:
        return re.sub(r"[\s•|]", "", "".join(item["text"] for item in items))

    assert words(blocks) == words(expected), name


def strip_svg(name: str, items: list[dict]) -> list[dict]:
    return json.loads(re.sub(r"bucket/\w+\.png", "bucket/x.png", json.dumps(items))) if name.endswith(".svg") else items


def test_random_documents_match_java():
    expected = load("java/random.json.gz")
    total = 0
    for case in load("random.json.gz"):
        blocks = parse_markdown(case["text"])
        for label, budget in BUDGETS.items():
            digests = [digest(item) for item in chunk(blocks, budget)]
            assert digests == expected[case["name"]][label], (case["name"], label)
            total += len(digests)
    # 防止样本空了，对比白跑
    assert total > 20_000


def test_routes_match_java():
    for mime, names in load("java/routes.json").items():
        for profile, expected in zip(("fast", "fidelity"), names, strict=True):
            if expected:
                name = route(mime, profile)
                assert JAVA_NAMES.get(name, name) == expected, (mime, profile)
            else:
                with pytest.raises(Exception, match="不支持"):
                    route(mime, profile)


async def test_mineru_requests_match_java():
    parsers, server = build_parsers()
    await parsers.parse(Source("broken.xlsx", "application/vnd.ms-excel", b"x" * 14, "doc-1", "http://a/"), "fidelity")
    assert server.requests[:4] == load("java/mineru_requests.json")
    assert server.requests[4]["path"] == "/result.zip"
