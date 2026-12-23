"""文本小工具。空白的定义和 Java 的 Character.isWhitespace 一致，已入库的分块都是按它切的。"""

import re

# 和 str.isspace 的区别：不含不换行空格（\u00a0、\u2007、\u202f）和 \x85
SPACES = "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2008\u2009\u200a\u2028\u2029\u205f\u3000"
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_TRAILING_BLANKS = re.compile(r"[ \t]+\n")
_BLANK_LINES = re.compile(r"\n{3,}")
_PARAGRAPH_GAP = re.compile(r"\n{2,}")
_CONTROL = "".join(map(chr, range(0x21)))


def strip(text: str) -> str:
    return text.strip(SPACES)


def trim(text: str) -> str:
    """Java 的 String.trim：去掉两端的空格和控制字符，不动全角空格。"""
    return text.strip(_CONTROL)


def has_text(text: str | None) -> bool:
    return bool(text) and bool(strip(text))


def replace_breaks(text: str, by: str) -> str:
    return _LINE_BREAK.sub(by, text)


def paragraphs(text: str) -> list[str]:
    """去 BOM 和行尾空白，再按空行分段。"""
    text = _TRAILING_BLANKS.sub("\n", text.replace("\ufeff", "").replace("\r\n", "\n"))
    text = trim(_BLANK_LINES.sub("\n\n", text))
    return [part for piece in _PARAGRAPH_GAP.split(text) if (part := strip(piece))]
