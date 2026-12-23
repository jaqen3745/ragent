"""把 Excel 单元格的值按数字格式显示成文字，效果对齐 Excel 里看到的样子。

只处理数字和日期两类，覆盖常见写法；看不懂的格式按常规格式显示，不丢值。
"""

import math
import re
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from functools import cache

_QUOTED = re.compile(r'"([^"]*)"|\\(.)|_.|\*.')
_BRACKET = re.compile(r"\[(?!h+\]|m+\]|s+\])([^\]]*)\]", re.IGNORECASE)
_DATE_TOKEN = re.compile(r"\[h+\]|\[m+\]|\[s+\]|yyyy|yy|m{1,5}|d{1,4}|h{1,2}|s{1,2}(?:\.0+)?|am/pm|a/p|上午/下午", re.IGNORECASE)
_NUMBER = re.compile(r"[#0?][#0?,]*(?:\.[#0?]*)?(?:E[+-]0+)?|\.[#0?]+", re.IGNORECASE)
_FRACTION = re.compile(r"([#0?]*)\s*\?+/(\?+|\d+)")
_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
# Excel 的第 0 天。1900 年 2 月 29 日并不存在，所以 60 之前要多加一天
_EPOCH = datetime(1899, 12, 30)
_LITERAL = "\0"


def is_date_format(fmt: str) -> bool:
    bare = _BRACKET.sub("", _QUOTED.sub("", fmt.split(";")[0]))
    return bool(re.search(r"[ymdhs]|上午", bare, re.IGNORECASE)) and bare.lower() != "general"


def format_number(value: float, fmt: str | None, *, date1904: bool = False) -> str:
    if not fmt or fmt.lower() in ("general", "@", "g/通用格式"):
        return general(value)
    try:
        if is_date_format(fmt):
            return _format_date(float(value), fmt, date1904)
        return _format_decimal(value, fmt)
    except (ValueError, ArithmeticError, OverflowError):
        return general(value)


def general(value: float) -> str:
    """整数全部显示，不像 Excel 那样超过 11 位就变成 1.23E+11，不然订单号会丢。"""
    if math.isnan(value):
        return ""
    number = Decimal(repr(value))
    size = abs(number)
    if number == number.to_integral_value() and size < Decimal(10) ** 15:
        return str(int(number))
    if size >= Decimal(10) ** 15 or size < Decimal("1e-9"):
        mantissa, exponent = f"{number:.5E}".split("E")
        return f"{_strip_zeros(mantissa)}E{int(exponent):+03d}"
    # 最多 10 位有效数字，正好盖掉浮点误差；整数部分更长时保留两位小数
    digits = max(10 - max(number.adjusted() + 1, 0), 2) if number.adjusted() >= 0 else 9 - number.adjusted()
    return _strip_zeros(f"{_round(number, digits):f}")


def _strip_zeros(text: str) -> str:
    return text.rstrip("0").rstrip(".") if "." in text else text


def _round(number: Decimal, digits: int) -> Decimal:
    return number.quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP)


# ------------------------------------------------------------------ 数字
def _format_decimal(value: float, fmt: str) -> str:
    sections = _split_sections(fmt)
    number = Decimal(repr(value))
    index = 0
    if number < 0 and len(sections) > 1:
        index, number = 1, -number
    elif number == 0 and len(sections) > 2:
        index = 2
    section, literals = _extract_literals(sections[index])
    if "general" in section.lower():
        return general(value)
    sign = "-" if number < 0 else ""
    number = abs(number)
    if fraction := _FRACTION.search(section):
        body = _fraction(number, fraction)
        text = section[: fraction.start()] + sign + body + section[fraction.end():]
    elif pattern := _NUMBER.search(section):
        number *= Decimal(100) ** section.count("%")
        text = section[: pattern.start()] + sign + _fill(number, pattern.group()) + section[pattern.end():]
    else:
        # 只有文字的格式，比如用 "-" 表示零
        text = section
    return _restore_literals(text, literals).strip()


def _split_sections(fmt: str) -> list[str]:
    """按分号分成正数、负数、零三段，引号里的分号不算。"""
    return re.findall(r'(?:"[^"]*"|\\.|[^;"\\])+', fmt) or [fmt]


def _extract_literals(section: str) -> tuple[str, list[str]]:
    literals: list[str] = []

    def keep(match: re.Match[str]) -> str:
        text = match.group(1) if match.group(1) is not None else match.group(2)
        if text is None:
            # 占位宽度和填充字符，只影响对齐
            return ""
        literals.append(text)
        return _LITERAL

    def bracket(match: re.Match[str]) -> str:
        # [$¥-804] 是货币符号，[Red] 之类是颜色和条件
        return match.group(1)[1:].split("-")[0] if match.group(1).startswith("$") else ""

    return _BRACKET.sub(bracket, _QUOTED.sub(keep, section)), literals


def _restore_literals(text: str, literals: list[str]) -> str:
    remaining = iter(literals)
    return re.sub(_LITERAL, lambda _: next(remaining, ""), text)


def _fill(number: Decimal, pattern: str) -> str:
    mantissa, _, exponent = pattern.upper().partition("E")
    if exponent:
        whole, _, decimals = mantissa.partition(".")
        power = number.adjusted() - (len(whole.replace(",", "")) - 1) if number else 0
        scaled = _fill(number.scaleb(-power), mantissa)
        return f"{scaled}E{'-' if power < 0 else '+' if exponent[0] == '+' else ''}{abs(power):0{len(exponent) - 1}d}"
    whole, _, decimals = mantissa.partition(".")
    # 末尾的逗号表示以千为单位
    while whole.endswith(","):
        whole, number = whole[:-1], number / 1000
    text = f"{_round(number, len(decimals)):f}"
    integer, _, fraction = text.partition(".")
    integer = integer.lstrip("0").rjust(whole.count("0"), "0")
    if "," in whole:
        integer = f"{int(integer or 0):,}" if integer else ""
    kept = len(decimals.rstrip("#?"))
    while len(fraction) > kept and fraction.endswith("0"):
        fraction = fraction[:-1]
    return (integer or "0") + ("." + fraction if fraction else "")


def _fraction(number: Decimal, match: re.Match[str]) -> str:
    denominator = match.group(2)
    whole = int(number) if match.group(1) else 0
    rest = Fraction(number) - whole
    if denominator.isdigit():
        bottom = int(denominator)
        top = round(rest * bottom)
    else:
        limited = rest.limit_denominator(10 ** len(denominator) - 1)
        top, bottom = limited.numerator, limited.denominator
    if top == bottom:
        whole, top = whole + 1, 0
    if not top:
        return str(whole)
    return f"{whole} {top}/{bottom}" if whole else f"{top}/{bottom}"


# ------------------------------------------------------------------ 日期
def _format_date(serial: float, fmt: str, date1904: bool) -> str:
    section, literals = _extract_literals(_split_sections(fmt)[0])
    elapsed = timedelta(days=serial)
    if date1904:
        serial += 1462
    elif 0 < serial < 60:
        serial += 1
    # 先凑到毫秒，抵消浮点误差
    moment = _EPOCH + timedelta(milliseconds=round(serial * 86_400_000))
    if not re.search(r"s+\.0", section, re.IGNORECASE):
        moment = (moment + timedelta(milliseconds=500)).replace(microsecond=0)
    tokens = _DATE_TOKEN.findall(section)
    half_day = any(token.lower() in ("am/pm", "a/p", "上午/下午") for token in tokens)
    out, last, before = [], 0, ""
    for match in _DATE_TOKEN.finditer(section):
        out.append(section[last:match.start()])
        token = match.group()
        following = section[match.end():]
        # m 紧跟着小时或后面是秒时是分钟，否则是月份
        minute = token.lower() in ("m", "mm") and (before[:1] in ("h", "[") or bool(_next_is_second(following)))
        out.append(_elapsed(elapsed, token) if token[0] == "[" else _date_part(moment, token, minute, half_day))
        before, last = token.lower(), match.end()
    return _restore_literals("".join(out) + section[last:], literals).strip()


@cache
def _next_is_second(following: str) -> bool:
    found = _DATE_TOKEN.search(following)
    return bool(found) and found.group().lower().lstrip("[").startswith("s")


def _elapsed(elapsed: timedelta, token: str) -> str:
    """[h] 是累计小时数，可以超过 24。"""
    return str(round(elapsed.total_seconds()) // {"h": 3600, "m": 60, "s": 1}[token[1].lower()])


def _date_part(moment: datetime, token: str, minute: bool, half_day: bool) -> str:
    key = token.lower()
    if minute:
        return f"{moment.minute:0{len(key)}d}"
    match key:
        case "yyyy":
            return f"{moment.year:04d}"
        case "yy":
            return f"{moment.year % 100:02d}"
        case "m" | "mm":
            return f"{moment.month:0{len(key)}d}"
        case "mmm":
            return moment.strftime("%b")
        case "mmmm":
            return moment.strftime("%B")
        case "mmmmm":
            return moment.strftime("%B")[0]
        case "d" | "dd":
            return f"{moment.day:0{len(key)}d}"
        case "ddd":
            return _WEEKDAYS[moment.weekday()][:3]
        case "dddd":
            return _WEEKDAYS[moment.weekday()]
        case "h" | "hh":
            hour = (moment.hour - 1) % 12 + 1 if half_day else moment.hour
            return f"{hour:0{len(key)}d}"
        case "am/pm":
            return "AM" if moment.hour < 12 else "PM"
        case "a/p":
            return "A" if moment.hour < 12 else "P"
        case "上午/下午":
            return "上午" if moment.hour < 12 else "下午"
    seconds = f"{moment.second:0{len(key.split('.')[0])}d}"
    if "." in key:
        width = len(key.split(".")[1])
        seconds += "." + f"{moment.microsecond:06d}"[:width]
    return seconds
