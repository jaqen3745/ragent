"""单张图片：用视觉模型写成一段文字，检索靠这段文字。"""

import base64
import re
import struct
from pathlib import PurePath

import resvg_py
from lxml import etree

from ragent_agent.errors import ClientError, ServiceError
from ragent_ingest.parsers.blocks import Asset, Picture
from ragent_ingest.text import has_text, strip

MAX_SVG_WIDTH = 1600
MAX_SVG_HEIGHT = 8000
# 只求文字看得清，不管 SVG 自己写的字体：机器上没有那种字体时，整段文字会直接消失。
# 用排在前面的、机器上有的那个；镜像里装的是文泉驿
_FONTS = "* { font-family: 'Noto Sans CJK SC', 'WenQuanYi Micro Hei', 'Microsoft YaHei', 'PingFang SC' !important }"
_LENGTH = re.compile(r"\s*([\d.]+)\s*(px)?\s*$")


async def parse_image(name: str, mime: str, data: bytes, describe, new_asset) -> tuple[Picture, Asset]:
    if mime == "image/svg+xml":
        data, mime = rasterize(data), "image/png"
    description = await describe(data, mime)
    if not has_text(description):
        raise ServiceError("图片识别没有返回内容")
    asset, url = new_asset(data, mime, "jpg" if mime in ("image/jpeg", "image/jpg") else "png")
    caption = PurePath(name).stem
    return Picture(url, mime, caption, caption, strip(description)), asset


def rasterize(svg: bytes) -> bytes:
    """视觉模型不认 SVG，转成白底 PNG。"""
    try:
        root = etree.fromstring(svg, etree.XMLParser(resolve_entities=False, no_network=True))
        width, height = _size(root)
        scale = min(1.0, MAX_SVG_WIDTH / width, MAX_SVG_HEIGHT / height)
        png = resvg_py.svg_to_bytes(
            svg_string=etree.tostring(root, encoding="unicode"), background="white", width=max(1, round(width * scale)),
            style_sheet=_FONTS,
        )
    except Exception as e:
        raise ClientError(f"SVG 图片打不开：{e}") from e
    return bytes(png)


def _size(root) -> tuple[float, float]:
    width, height = _LENGTH.match(root.get("width", "")), _LENGTH.match(root.get("height", ""))
    if width and height:
        return max(1.0, float(width.group(1))), max(1.0, float(height.group(1)))
    box = [float(value) for value in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if value]
    if len(box) == 4 and box[2] > 0 and box[3] > 0:
        return MAX_SVG_WIDTH, MAX_SVG_WIDTH * box[3] / box[2]
    return MAX_SVG_WIDTH, MAX_SVG_WIDTH


def png_size(data: bytes) -> tuple[int, int]:
    return struct.unpack(">II", data[16:24])


def data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"
