"""工具统一用北京时间，不随部署机器的时区变。"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def now() -> datetime:
    return datetime.now(ZONE)


def today() -> date:
    return now().date()


def parse_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value and len(value) == 10 else None
    except ValueError:
        return None


def add_months(day: date, months: int) -> date:
    """月末溢出时取当月最后一天，3 月 31 日往前一个月是 2 月 28 日。"""
    index = day.year * 12 + day.month - 1 + months
    year, month = index // 12, index % 12 + 1
    for last in (day.day, 30, 29, 28):
        try:
            return date(year, month, min(day.day, last))
        except ValueError:
            continue
    raise ValueError(f"日期超出范围: {day} {months:+d} 个月")
