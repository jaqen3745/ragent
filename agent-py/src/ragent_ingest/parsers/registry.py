"""按文件类型和档位选解析器。类型由 Java 识别好传过来。"""

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from ragent_agent.errors import ClientError
from ragent_ingest.parsers import mineru
from ragent_ingest.parsers.blocks import Asset, Block, Parsed
from ragent_ingest.parsers.encoding import decode
from ragent_ingest.parsers.excel import parse_excel
from ragent_ingest.parsers.image import parse_image
from ragent_ingest.parsers.markdown import parse_markdown
from ragent_ingest.parsers.mineru import Mineru
from ragent_ingest.parsers.table import parse_csv
from ragent_ingest.parsers.web import parse_html, parse_rtf, parse_text, parse_xml

FAST = "fast"
FIDELITY = "fidelity"

_OFFICE = "application/vnd.openxmlformats-officedocument"
_LAYOUT = {
    "application/pdf", "application/x-pdf", "application/msword", "application/vnd.ms-word", "application/vnd.ms-powerpoint",
    f"{_OFFICE}.wordprocessingml.document", f"{_OFFICE}.presentationml.presentation", f"{_OFFICE}.presentationml.slideshow",
}
_SPREADSHEET = {f"{_OFFICE}.spreadsheetml.sheet", "application/vnd.ms-excel"}
_IMAGES = {"image/png", "image/jpeg", "image/jpg", "image/svg+xml"}
# 数据通道里按大类限制文件、写条件
FILE_TYPES = ("PDF", "WORD", "PPT", "EXCEL", "CSV", "MARKDOWN", "HTML", "TEXT", "IMAGE")

# 文件类型 → 解析器的名字和实现，都是同步的，放到线程里跑
_LOCAL: dict[str, tuple[str, Callable[[bytes], list[Block] | tuple[list[Block], str]]]] = {
    **dict.fromkeys(["text/x-web-markdown", "text/markdown", "text/x-markdown", "text/plain"],
                    ("Markdown", lambda data: parse_markdown(decode(data)))),
    **dict.fromkeys(["text/csv", "application/csv", "text/comma-separated-values"], ("Csv", parse_csv)),
    **dict.fromkeys([*_SPREADSHEET, "application/x-tika-msoffice", "application/x-tika-ooxml"], ("Excel", parse_excel)),
    **dict.fromkeys(["text/html", "application/xhtml+xml"], ("Html", parse_html)),
    "application/xml": ("Xml", parse_xml),
    "application/rtf": ("Rtf", parse_rtf),
    "application/json": ("Text", parse_text),
}

# 同时在本机解析几份，免得几个大 Excel 一起把内存撑爆
_LOCAL_CONCURRENCY = 4
# 源代码、日志等其余的 text/*
_TEXT = ("Text", parse_text)

Describe = Callable[[bytes, str], Awaitable[str]]


@dataclass(frozen=True)
class Source:
    name: str
    mime: str
    data: bytes
    document_id: str
    # 图片的公开地址前缀，文件由 Java 存
    asset_base_url: str


class Parsers:
    def __init__(self, cloud: Mineru, describe: Describe, describe_embedded: bool = True):
        self._cloud = cloud
        self._describe = describe
        self._describe_embedded = describe_embedded
        self._slots = asyncio.Semaphore(_LOCAL_CONCURRENCY)

    async def parse(self, source: Source, profile: str = FAST) -> Parsed:
        name = route(source.mime, profile)

        def new_asset(data: bytes, mime: str, extension: str) -> tuple[Asset, str]:
            # 按文档归类才好清理；内容没变名字就不变，以前的聊天记录里引用的图片才一直能打开
            asset = Asset(f"{source.document_id}/{hashlib.sha256(data).hexdigest()[:32]}.{extension}", mime, data)
            return asset, source.asset_base_url + asset.key

        if name == mineru.NAME:
            describe = self._describe if self._describe_embedded else None
            return await self._cloud.parse(source.name, source.document_id, source.data, describe, new_asset)
        if name == "Image":
            picture, asset = await parse_image(source.name, _normalize(source.mime), source.data, self._describe, new_asset)
            return Parsed(name, [picture], [asset])
        async with self._slots:
            result = await asyncio.to_thread(_LOCAL.get(_normalize(source.mime), _TEXT)[1], source.data)
        blocks, note = result if isinstance(result, tuple) else (result, "")
        return Parsed(name, blocks, note=note)


def route(mime: str, profile: str) -> str:
    """返回解析器名字。没有专属档位的格式，选哪档都一样。"""
    mime = _normalize(mime)
    if mime in _LAYOUT or (profile == FIDELITY and mime in _SPREADSHEET):
        return mineru.NAME
    if mime in _IMAGES:
        return "Image"
    if mime in _LOCAL:
        return _LOCAL[mime][0]
    if mime.startswith("text/"):
        return _TEXT[0]
    raise ClientError(f"不支持的文件类型：{mime}")


def file_type(mime: str) -> str:
    mime = _normalize(mime)
    if mime in _IMAGES:
        return "IMAGE"
    if mime in _SPREADSHEET or mime.startswith("application/x-tika"):
        return "EXCEL"
    for part, name in (("pdf", "PDF"), ("word", "WORD"), ("powerpoint", "PPT"), ("presentation", "PPT"), ("csv", "CSV"),
                       ("comma-separated", "CSV"), ("markdown", "MARKDOWN"), ("html", "HTML")):
        if part in mime:
            return name
    return "TEXT"


def _normalize(mime: str) -> str:
    return mime.split(";")[0].strip().lower()
