from datetime import datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, ToolError, tool


@tool(
    "current_date",
    "查询指定时区的当前公历日期和星期，默认使用 Asia/Shanghai；需要理解今天、明天、后天、下周等相对日期时先调用本工具",
    read_only=True,
)
async def current_date(
    ctx: ToolContext,
    timezone: Annotated[
        str, Field(description="IANA 时区名称，如 Asia/Shanghai、UTC；不填默认 Asia/Shanghai")
    ] = "Asia/Shanghai",
) -> str:
    try:
        zone = ZoneInfo(timezone)
    except (KeyError, OSError, ValueError) as e:
        raise ToolError("无效的时区名称，请使用 IANA 时区，如 Asia/Shanghai、UTC") from e
    today = datetime.now(zone).date()
    return f"当前日期: {today}\n星期: {clock.WEEKDAYS[today.weekday()]}\n时区: {timezone}"
