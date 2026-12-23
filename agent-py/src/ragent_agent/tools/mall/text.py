"""给模型看的文字怎么排：金额、时间、打码、规格、售后窗口。"""

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from ragent_agent.tools import clock

EMPTY = "-"
ON_SALE = "在售"
# 签收次日起算的自然日
RETURN_DAYS = 7
QUALITY_DAYS = 15
# 先认“区”：要的是区不是市
_DISTRICT = ("区", "县", "旗", "市")
# jsonb 会按键长重排，照它的顺序读，同一款的各配置之间对不齐
_SPEC_ORDER = (
    "容量", "颜色", "尺寸", "表壳尺寸", "表壳材质", "连接", "芯片", "核心配置", "面板", "支架", "充电盒", "包装规格", "屏幕",
)  # fmt: skip


def money(value: Decimal | None) -> str:
    return str((value or Decimal(0)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def decimal(value: float | str | None) -> Decimal | None:
    """认不出来按没给处理。兜底成 0 会把够门槛的券判成不可用。"""
    try:
        amount = Decimal(str(value).strip()) if value is not None else None
        return amount if amount is None or amount.is_finite() else None
    except ArithmeticError:
        return None


def date_time(value: datetime | None) -> str:
    return f"{value.astimezone(clock.ZONE):%Y-%m-%d %H:%M}" if value else EMPTY


def day_of(value: datetime) -> date:
    return value.astimezone(clock.ZONE).date()


def mask_phone(phone: str | None) -> str:
    """留前 3 后 4。认不出的短号码只留首尾，不能因为格式陌生就原样给出去。"""
    phone = (phone or "").strip()
    if not phone:
        return EMPTY
    head, tail = (3, 4) if len(phone) > 7 else (1, 1)
    hidden = len(phone) - head - tail
    return phone[:head] + "*" * hidden + phone[-tail:] if hidden > 0 else phone


def mask_address(address: str | None) -> str:
    """只到区级，取第一个“区”。“浦东新区张江高科技园区”按最后一个截等于没打码。"""
    address = (address or "").strip()
    if not address:
        return EMPTY
    for suffix in _DISTRICT:
        if (index := address.find(suffix)) > 0:
            return address[: index + 1]
    return address[:6]


def specs(values: Mapping[str, Any] | None) -> str:
    if not values:
        return EMPTY
    # 顺序表里没列到的也要出现，否则新加一个规格会悄悄消失
    keys = [k for k in _SPEC_ORDER if values.get(k) is not None] + [k for k in values if k not in _SPEC_ORDER]
    return " / ".join(f"{k} {values[k]}" for k in keys)


def stock_label(status: str, stock: int) -> str:
    if status != ON_SALE:
        return status
    if stock <= 0:
        return "在售缺货"
    return f"仅剩 {stock} 件" if stock <= 5 else f"有货 {stock} 件"


def split(value: str | None) -> list[str]:
    """逗号、顿号、空白都当分隔符，模型写哪种都得认。"""
    return list(dict.fromkeys(part for part in re.split(r"[,，、\s]+", value or "") if part))


def deadline(received: datetime, days: int) -> date:
    """售后窗口的截止日，当天 24:00 截止，和签收的钟点无关。"""
    return day_of(received) + timedelta(days=days)


def return_window(received: datetime, today: date) -> str:
    """两个窗口一起报并给出日期。只说七天无理由过了，模型会以为售后彻底没门；只给天数，它会自己推日期。"""
    no_reason, quality = deadline(received, RETURN_DAYS), deadline(received, QUALITY_DAYS)

    def left(end: date) -> str:
        days = (end - today).days
        return "今天是最后一天" if days == 0 else f"今天之后还有 {days} 天"

    head = f"原订单售后窗口: 已签收 {(today - day_of(received)).days} 天；"
    if today <= no_reason:
        return f"{head}七天无理由 {no_reason} 24:00 截止（{left(no_reason)}）；十五天质量问题 {quality} 24:00 截止"
    if today <= quality:
        return f"{head}七天无理由已于 {no_reason} 截止；十五天质量问题 {quality} 24:00 截止（{left(quality)}）"
    return f"{head}七天无理由已于 {no_reason} 截止；十五天质量问题已于 {quality} 截止"
