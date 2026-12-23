"""Java 版的录制结果，和把 Python 结果转成同样形状的工具。"""

import gzip
import hashlib
import json
from functools import cache
from pathlib import Path
from typing import Any

from ragent_ingest.chunking import Budget, Chunk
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

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "agent-py/tests/fixtures/ingest"
FILES = FIXTURES / "files"
# Java 录制时的路径 → 现在的位置
MOVED = {"rag/src/test/resources/fixtures/chunking/images/": "agent-py/tests/fixtures/ingest/documents/",
         "rag/src/test/resources/fixtures/chunking/": "agent-py/tests/fixtures/ingest/documents/"}

BUDGETS = {
    "default": Budget(max_chars=1024, overlap_chars=128, rows_per_chunk=50),
    "tight": Budget(max_chars=300, overlap_chars=60, rows_per_chunk=5),
    "rows": Budget(max_chars=4000, overlap_chars=200, rows_per_chunk=5),
    "strict": Budget(max_chars=512, overlap_chars=64, rows_per_chunk=20, tolerance_factor=1),
    "whole": Budget(max_chars=-1, overlap_chars=0, rows_per_chunk=-1),
}


@cache
def load(name: str) -> Any:
    path = FIXTURES / name
    return json.loads(gzip.decompress(path.read_bytes()) if name.endswith(".gz") else path.read_bytes())


def sample(path: str) -> bytes:
    for old, new in MOVED.items():
        path = path.replace(old, new)
    return (ROOT / path).read_bytes()


def block_dict(block: Block) -> dict[str, Any]:
    match block:
        case Heading():
            return {"type": "HeadingBlock", "level": block.level, "text": block.text}
        case Paragraph():
            return {"type": "ParagraphBlock", "text": block.text}
        case Table():
            return {"type": "TableBlock", "headers": block.headers, "rows": block.rows}
        case HtmlTable():
            return {"type": "HtmlTableBlock", "html": block.html}
        case Picture():
            return {"type": "ImageBlock", "asset": {"publicUrl": block.url, "mime": block.mime}, "caption": block.caption,
                    "altText": block.alt, "description": block.description}
        case CodeBlock():
            return {"type": "CodeBlock", "language": block.language, "code": block.code}
        case ListBlock():
            return {"type": "ListBlock", "ordered": block.ordered, "items": block.items}


def chunk_dict(chunk: Chunk, source: str) -> dict[str, Any]:
    return {"content": chunk.content, "embeddingText": chunk.embedding_text, "outline": list(chunk.outline),
            "metadata": {**chunk.metadata, "source_file": source}}


def digest(chunk: Chunk) -> str:
    text = "\0".join([chunk.content, chunk.embedding_text, "\1".join(chunk.outline)])
    return hashlib.sha256(text.encode()).hexdigest()[:12]
