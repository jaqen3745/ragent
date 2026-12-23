"""时间。

表里的 TIMESTAMP 不带时区，Java 按它所在时区的本地时间写，这里必须用同一个时区。
"""

import os
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo(os.environ.get("TZ") or "Asia/Shanghai")


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def now_local() -> datetime:
    """写进数据库用的本地时间，不带时区。"""
    return datetime.now(TIMEZONE).replace(tzinfo=None)


def block_time() -> str:
    """块的产生时刻，前端约定的格式。"""
    return now_local().strftime("%Y-%m-%dT%H:%M:%S")


def to_api_time(value: datetime | None) -> str | None:
    """接口返回 UTC，格式和 Java 一致：2026-12-23T13:01:02.345Z。"""
    if value is None:
        return None
    utc = value.replace(tzinfo=TIMEZONE).astimezone(UTC)
    return f"{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z"
