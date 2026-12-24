"""解析和分块的结果，和录下的样本逐条比对。"""

import json
import re

import pytest

from ragent_agent.config import MineruSettings
from ragent_agent.errors import AppError
from ragent_ingest.chunking import chunk
from ragent_ingest.parsers.markdown import parse_markdown
from ragent_ingest.parsers.mineru import Mineru
from ragent_ingest.parsers.registry import Parsers, Source, route
from tests.ingest.baseline import BUDGETS, ROOT, block_dict, chunk_dict, digest
from tests.ingest.fakes import FakeMineru, describe
from tests.support import recorded

SAMPLES = recorded.load("ingest/expected/files.json.gz")
CASES = [(path, profile) for path, item in SAMPLES.items() for profile in ("fast", "fidelity") if profile in item]


def build_parsers() -> tuple[Parsers, FakeMineru]:
    server = FakeMineru()
    settings = MineruSettings(api_url="http://mineru.test/api/v4", api_key="test-key", poll_interval_seconds=0)
    return Parsers(Mineru(settings, server.client()), describe), server


@pytest.mark.parametrize(("path", "profile"), CASES, ids=[f"{path.rsplit('/', 1)[-1]}-{profile}" for path, profile in CASES])
async def test_files(path: str, profile: str):
    name = path.rsplit("/", 1)[-1]
    parsers, _ = build_parsers()
    source = Source(name, SAMPLES[path]["mime"], (ROOT / path).read_bytes(), "doc-1", "http://assets.test/bucket/")
    try:
        parsed = await parsers.parse(source, profile)
    except AppError as e:
        result = {"error": str(e)}
    else:
        chunks = {label: [chunk_dict(item, name) for item in chunk(parsed.blocks, budget)] for label, budget in BUDGETS.items()}
        result = {"parser": parsed.parser, "blocks": [block_dict(block) for block in parsed.blocks], "chunks": chunks}
    if name.endswith(".svg"):  # 渲染出来的图片和机器上的字体有关，文件名是按图片内容取的
        result = json.loads(re.sub(r"[0-9a-f]{32}\\.png", "x.png", json.dumps(result)))
    recorded.check("ingest/expected/files.json.gz", json.loads(json.dumps(result)), path, profile)


def test_random_documents():
    digests = {
        case["name"]: {label: [digest(item) for item in chunk(parse_markdown(case["text"]), budget)] for label, budget in BUDGETS.items()}
        for case in recorded.load("ingest/random.json.gz")
    }
    # 防止样本空了，对比白跑
    assert sum(len(items) for labels in digests.values() for items in labels.values()) > 20_000
    recorded.check("ingest/expected/random.json.gz", digests)


def test_routes():
    def chosen(mime: str, profile: str) -> str | None:
        try:
            return route(mime, profile)
        except AppError as e:
            assert "不支持" in str(e)
            return None

    mimes = recorded.load("ingest/expected/routes.json")
    recorded.check("ingest/expected/routes.json", {mime: [chosen(mime, profile) for profile in ("fast", "fidelity")] for mime in mimes})


async def test_mineru_requests():
    parsers, server = build_parsers()
    await parsers.parse(Source("broken.xlsx", "application/vnd.ms-excel", b"x" * 14, "doc-1", "http://a/"), "fidelity")
    recorded.check("ingest/expected/mineru_requests.json", server.requests)
