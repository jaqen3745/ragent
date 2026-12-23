"""会议室空闲查询和预订。占用时段按“会议室 + 日期”固定，查完再订才不会对不上。"""

import re
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal

from pydantic import Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, ToolError, tool
from ragent_agent.tools.demo import seeded, serial
from ragent_agent.tools.enterprise.leave import CURRENT_EMPLOYEE

# 时刻一律用当天第几分钟表示
_OPEN, _CLOSE = 9 * 60, 21 * 60
# 单次预订时长上限，拦住模型把“下午”摊成一整天
_MAX_MINUTES = 4 * 60
_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")


@dataclass(frozen=True)
class _Room:
    id: str
    name: str
    location: str
    capacity: int
    equipment: str


_ROOMS = {room.id: room for room in (
    _Room("A701", "光明顶", "西溪园区A楼7F", 12, "视频会议、白板"),
    _Room("A703", "桃花岛", "西溪园区A楼7F", 6, "白板"),
    _Room("B305", "聚贤庄", "西溪园区B楼3F", 20, "投屏、视频会议"),
    _Room("B308", "百花谷", "西溪园区B楼3F", 4, "电话间"),
    _Room("C502", "侠客岛", "紫金港园区C楼5F", 8, "投屏"),
    _Room("C509", "黑木崖", "紫金港园区C楼5F", 30, "视频会议、音响"),
)}  # fmt: skip


@tool(
    "meeting_room_query",
    "查询指定日期各会议室的占用与空闲情况，支持按时段和容纳人数筛选，"
    "返回会议室名称、ID、位置、容纳人数、设备与已占用时段，预订前应先用本工具确认空闲",
    read_only=True,
)
async def meeting_room_query(
    ctx: ToolContext,
    date: Annotated[str, Field(description="查询日期，格式 yyyy-MM-dd，如 2026-09-07")],
    startTime: Annotated[
        str | None, Field(description="时段开始时间，格式 HH:mm，如 14:00，不填则返回全天占用情况")
    ] = None,
    endTime: Annotated[
        str | None, Field(description="时段结束时间，格式 HH:mm，如 15:30，与开始时间成对提供")
    ] = None,
    capacity: Annotated[int | None, Field(description="最少容纳人数，不填则不限")] = None,
) -> str:
    day = clock.parse_date(date)
    if day is None:
        raise ToolError("查询日期缺失或格式不正确，需要 yyyy-MM-dd 格式")
    start, end = _minute(startTime), _minute(endTime)
    if (startTime and start is None) or (endTime and end is None):
        raise ToolError("时段格式不正确，需要 HH:mm 格式的开始时间与结束时间")
    slot = (start, end) if start is not None and end is not None else None
    if slot and slot[1] <= slot[0]:
        raise ToolError("结束时间不晚于开始时间，请确认后重新查询")

    filters = [f"时段: {_clock(slot)}"] if slot else []
    if capacity is not None:
        filters.append(f"最少容纳: {capacity} 人")
    lines = [f"【{day} 会议室空闲情况】", ""]
    if filters:
        lines += ["筛选条件: " + "，".join(filters), ""]
    rooms = [room for room in _ROOMS.values() if capacity is None or room.capacity >= capacity]
    if not rooms:
        return "\n".join([*lines, "没有符合容纳人数要求的会议室"])
    free = 0
    for room in rooms:
        busy = _busy(room, day)
        lines.append(f"{room.name} | ID: {room.id} | {room.location} | 容纳 {room.capacity} 人 | {room.equipment}")
        lines.append(f"   已占用: {_clock(*busy) if busy else '全天空闲'}")
        if slot:
            ok = not _conflicts(slot, busy)
            free += ok
            lines.append(f"   所选时段: {'空闲，可预订' if ok else '已被占用'}")
        lines.append("")
    lines.append(f"所选时段共 {free} 间可预订" if slot
                 else "可预订时段为 09:00 至 21:00，预订请提供会议室ID、日期、起止时间与会议主题")
    return "\n".join(lines)


@tool(
    "meeting_room_book",
    "为当前登录员工预订会议室，预订成功后会占用该时段并通知参会人。本工具会产生真实业务副作用，"
    "会议室ID与时段必须先经空闲查询确认",
    read_only=False,
)
async def meeting_room_book(
    ctx: ToolContext,
    roomId: Annotated[
        Literal["A701", "A703", "B305", "B308", "C502", "C509"],
        Field(title="会议室ID", description="会议室ID（不是会议室名称），如 A701，需取自空闲查询结果"),
    ],
    date: Annotated[str, Field(title="日期", description="预订日期，格式 yyyy-MM-dd")],
    startTime: Annotated[
        str, Field(title="开始时间", description="开始时间，格式 HH:mm，可预订时段为 09:00 至 21:00")
    ],
    endTime: Annotated[str, Field(title="结束时间", description="结束时间，格式 HH:mm")],
    topic: Annotated[
        str, Field(title="会议主题", description="会议主题，据实填写用户说明的内容，不要代为编造")
    ],
) -> str:
    room, day = _ROOMS[roomId], clock.parse_date(date)
    start, end = _minute(startTime), _minute(endTime)
    if day is None:
        raise ToolError("预订日期缺失或格式不正确，需要 yyyy-MM-dd 格式")
    if start is None or end is None:
        raise ToolError("预订时段缺失或格式不正确，需要 HH:mm 格式的开始时间与结束时间")
    if end <= start:
        raise ToolError("结束时间不晚于开始时间，请确认后重新提交")
    if start < _OPEN or end > _CLOSE:
        raise ToolError("预订时段需落在 09:00 至 21:00 之间")
    if end - start > _MAX_MINUTES:
        raise ToolError(
            f"单次预订时长 {_length(end - start)}，已超过 {_MAX_MINUTES // 60} 小时上限，请向用户确认实际时段"
        )
    if conflicts := _conflicts((start, end), _busy(room, day)):
        # 连同占用的时段一起给，让模型换时段而不是硬试
        raise ToolError(
            f"{room.name}（ID: {room.id}）在 {day} 的 {_clock((start, end))} 时段已被占用（{_clock(*conflicts)}），"
            "请改约其他时段或会议室"
        )
    return "\n".join([
        "【会议室预订成功】", "",
        f"预订号: {serial('MR', clock.today())}", f"预订人: {CURRENT_EMPLOYEE}",
        f"会议室: {room.name}（ID: {room.id}，{room.location}，容纳 {room.capacity} 人，{room.equipment}）",
        f"会议时间: {day} {_clock((start, end))}，时长 {_length(end - start)}", f"会议主题: {topic}",
        "该时段已锁定，如需取消请到办公工作台的我的预订中操作",
    ])  # fmt: skip


type _Slot = tuple[int, int]


def _busy(room: _Room, day: date) -> list[_Slot]:
    rng = seeded("room", room.id, day)
    slots: list[_Slot] = []
    cursor = _OPEN
    for _ in range(rng.randrange(3)):
        start = cursor + 30 * rng.randrange(5)
        cursor = start + 60 * (1 + rng.randrange(2))
        if cursor > _CLOSE:
            break
        slots.append((start, cursor))
    return slots


def _conflicts(slot: _Slot, busy: list[_Slot]) -> list[_Slot]:
    return [other for other in busy if slot[0] < other[1] and slot[1] > other[0]]


def _minute(value: str | None) -> int | None:
    match = _TIME.fullmatch(value or "")
    return int(match[1]) * 60 + int(match[2]) if match else None


def _clock(*slots: _Slot) -> str:
    return "，".join(f"{a // 60:02d}:{a % 60:02d}-{b // 60:02d}:{b % 60:02d}" for a, b in slots)


def _length(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    return " ".join(part for part in (f"{hours} 小时" if hours else "", f"{rest} 分钟" if rest else "") if part)
