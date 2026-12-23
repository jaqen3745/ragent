"""字节转文本：认 BOM 和 UTF-8，再认 GBK 和 Big5，都不像才靠通用探测。

通用探测在短文本上经常猜错，中文文件最常见的就是 GBK，所以先单独判断。
"""

import codecs
import re

from charset_normalizer import from_bytes

_BOMS = [(codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")]
_PAIR = re.compile(rb"[\x81-\xfe][\x40-\xfe]")
# 常用字在两种编码里的位置：GB2312 两个字节都不小于 A1，Big5 常用字的首字节在 A1 到 C6
_GB_COMMON = re.compile(rb"[\xa1-\xf7][\xa1-\xfe]")
_BIG5_COMMON = re.compile(rb"[\xa1-\xc6][\x40-\xfe]")
_COMMON_SHARE = 0.9
_SAMPLE_BYTES = 64 * 1024


def decode(data: bytes) -> str:
    return data.decode(detect(data), errors="replace")


def detect(data: bytes) -> str:
    for bom, encoding in _BOMS:
        if data.startswith(bom):
            return encoding
    try:
        data.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError as e:
        # 前面都读得通，只是有个别坏字节，坏的地方显示成替换符
        if data[: e.start].count(b"\n") > 20 and not data[: e.start].isascii():
            return "utf-8"
    sample = data[:_SAMPLE_BYTES]
    for encoding, common in (("gb18030", _GB_COMMON), ("big5", _BIG5_COMMON)):
        if _decodes(data, encoding) and _share(sample, common) >= _COMMON_SHARE:
            return encoding
    best = from_bytes(sample).best()
    return best.encoding if best else "gb18030"


def _decodes(data: bytes, encoding: str) -> bool:
    try:
        data.decode(encoding)
        return True
    except UnicodeDecodeError:
        return False


def _share(sample: bytes, common: re.Pattern[bytes]) -> float:
    """双字节字符里常用字占多少。"""
    pairs = _PAIR.findall(sample)
    return sum(common.fullmatch(pair) is not None for pair in pairs) / len(pairs) if pairs else 0
