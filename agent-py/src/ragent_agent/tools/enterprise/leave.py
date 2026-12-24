"""假期查询和请假申请。"""

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, ToolError, tool
from ragent_agent.tools.demo import seeded, serial

# 演示系统没有员工账号，固定当前员工，不开放给模型指定
CURRENT_EMPLOYEE = "张三"
APPROVER = "李经理"
LeaveType = Literal["年假", "调休", "病假", "事假"]
_APPROVERS = ("李经理", "王总监", "赵主管")
# 单次请假的自然日上限，拦住模型把“休一阵子”放大成整年
_MAX_SPAN_DAYS = 30


@dataclass(frozen=True)
class _Record:
    type: str
    start: date
    end: date
    days: float
    approver: str


@dataclass
class _Grant:
    """一次加班换来的调休，90 天内有效。"""

    overtime: date
    expire: date
    granted: float
    remaining: float


@dataclass
class _Profile:
    name: str
    year: int
    service_months: int
    hired: date
    quota: int
    carried: int
    records: list[_Record] = field(default_factory=list)
    grants: list[_Grant] = field(default_factory=list)

    def of(self, kind: str) -> list[_Record]:
        return [r for r in self.records if r.type == kind]

    def used(self, kind: str) -> float:
        return sum(r.days for r in self.of(kind))

    @property
    def deadline(self) -> date:
        """上年结转的年假要在这天之前用掉。"""
        return date(self.year, 6, 30)

    @property
    def carried_used(self) -> float:
        return min(self.carried, sum(r.days for r in self.of("年假") if r.end <= self.deadline))


@tool(
    "leave_query",
    "查询员工的假期额度与余额，支持年假、调休、病假、事假，年假返回全年额度、上年结转天数与截止日、已休天数和当前可用余额，"
    "也可返回请假明细",
    read_only=True,
)
async def leave_query(
    ctx: ToolContext,
    employeeName: Annotated[str | None, Field(description="员工姓名或工号，不填则查询当前登录员工")] = None,
    leaveType: Annotated[LeaveType, Field(description="假期类型：年假、调休、病假、事假，默认年假")] = "年假",
    year: Annotated[int | None, Field(description="查询年度，如 2026，不填则查询当前年度")] = None,
    queryType: Annotated[
        Literal["balance", "detail"], Field(description="查询类型：balance(余额与额度)、detail(请假明细)")
    ] = "balance",
) -> str:
    today = clock.today()
    profile = _profile(employeeName or CURRENT_EMPLOYEE, year if year and year > 0 else today.year, today)
    if queryType == "detail":
        return _detail(profile, leaveType)
    if leaveType == "年假":
        return _annual(profile, today)
    return _compensatory(profile, today) if leaveType == "调休" else _plain(profile, leaveType)


def _annual(p: _Profile, today: date) -> str:
    years, rest = divmod(p.service_months, 12)
    left = p.carried - p.carried_used
    expired = left if today > p.deadline else 0
    available = p.quota - (p.used("年假") - p.carried_used) + (left - expired)
    lines = [
        f"【{p.name} {p.year} 年年假余额】", "",
        f"入职日期: {p.hired}（工龄 {years} 年{f' {rest} 个月' if rest else ''}）",
        f"全年额度: {_days(p.quota)} 天，{p.year}-01-01 一次性发放",
        f"上年结转: {_days(p.carried)} 天，截止 {p.deadline}",
        f"  结转部分已使用: {_days(p.carried_used)} 天",
        f"  结转部分逾期清零: {_days(expired)} 天",
        f"本年已休: {_days(p.used('年假'))} 天，共 {len(p.of('年假'))} 次",
        f"当前可用: {_days(available)} 天",
    ]  # fmt: skip
    if records := p.of("年假"):
        lines.append(f"最近一次年假: {_span(records[-1])}")
    return "\n".join(lines)


def _compensatory(p: _Profile, today: date) -> str:
    left = [g for g in p.grants if g.remaining > 0]
    valid = [g for g in left if g.expire >= today]
    lines = [
        f"【{p.name} {p.year} 年调休余额】", "",
        f"当前可用: {_days(sum(g.remaining for g in valid))} 天",
        f"本年已休: {_days(p.used('调休'))} 天",
        f"逾期清零: {_days(sum(g.remaining for g in left if g.expire < today))} 天",
        "", "【调休来源】",
    ]  # fmt: skip
    lines += [
        f"  {g.overtime} 加班 {_days(g.granted)} 天，{g.expire} 到期，剩余 {_days(g.remaining)} 天" for g in valid
    ] or ["  当前无未到期的调休额度"]
    return "\n".join(lines)


def _plain(p: _Profile, kind: str) -> str:
    records = p.of(kind)
    lines = [f"【{p.name} {p.year} 年{kind}使用情况】", "", f"本年已休: {_days(p.used(kind))} 天，共 {len(records)} 次"]
    if records:
        lines.append(f"最近一次: {_span(records[-1])}")
    return "\n".join([*lines, f"{kind}不设年度额度，按实际发生逐次登记"])


def _detail(p: _Profile, kind: str) -> str:
    head, records = f"【{p.name} {p.year} 年{kind}请假明细】\n\n", p.of(kind)
    if not records:
        return f"{head}本年度暂无{kind}记录"
    rows = [
        f"{i}. {r.start} 至 {r.end} | {_days(r.days)} 天 | 已批准 | 审批人: {r.approver}"
        for i, r in enumerate(records, 1)
    ]
    return f"{head}共 {len(records)} 条，合计 {_days(p.used(kind))} 天：\n\n" + "\n".join(rows)


def _span(record: _Record) -> str:
    return f"{record.start} 至 {record.end}，{_days(record.days)} 天"


def _days(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:.1f}"


def _half(value: float) -> float:
    """四舍五入到半天。"""
    return math.floor(value * 2 + 0.5) / 2


def _profile(name: str, year: int, today: date) -> _Profile:
    rng = seeded("leave", name, year)
    months = 24 + rng.randrange(72)
    p = _Profile(name, year, months, clock.add_months(today, -months), min(15, 10 + (months // 12 - 1) // 3),
                 1 + rng.randrange(5))
    last_month = today.month if year >= today.year else 12

    def records(kind: str, total: float) -> None:
        month = 1
        while total >= 0.5 and month <= last_month:
            take = min(total, 0.5 + 0.5 * rng.randrange(6))
            start = date(year, month, 1) + timedelta(days=rng.randrange(24))
            end = start + timedelta(days=max(0, math.ceil(take) - 1))
            p.records.append(_Record(kind, start, end, take, rng.choice(_APPROVERS)))
            total -= take
            month += 1 + rng.randrange(3)

    records("年假", _half((p.quota + p.carried) * (0.35 + rng.random() * 0.35)))
    records("病假", _half(rng.random() * 4))
    records("事假", _half(rng.random() * 3))
    for _ in range(2 + rng.randrange(3)):
        overtime = date(year, 1 + rng.randrange(last_month), 1) + timedelta(days=rng.randrange(27))
        granted = 0.5 + 0.5 * rng.randrange(4)
        p.grants.append(_Grant(overtime, overtime + timedelta(days=90), granted, granted))
    p.grants.sort(key=lambda g: g.overtime)
    records("调休", _half(sum(g.granted for g in p.grants) * rng.random() * 0.6))
    # 先到期的先用
    used = p.used("调休")
    for grant in p.grants:
        take = min(used, grant.remaining)
        grant.remaining -= take
        used -= take
    p.records.sort(key=lambda r: r.start)
    return p


@tool(
    "leave_submit",
    "为当前登录员工提交请假申请，提交后进入直属经理审批流程。本工具会产生真实业务副作用，日期与事由必须来自用户明确说明，"
    "建议先用假期余额查询确认额度是否充足",
    read_only=False,
)
async def leave_submit(
    ctx: ToolContext,
    leaveType: Annotated[LeaveType, Field(title="假期类型", description="假期类型：年假、调休、病假、事假")],
    startDate: Annotated[
        str, Field(title="开始日期", description="请假开始日期，格式 yyyy-MM-dd，如 2026-09-07")
    ],
    endDate: Annotated[
        str, Field(title="结束日期", description="请假结束日期，格式 yyyy-MM-dd，当天请假填与开始日期相同的值")
    ],
    reason: Annotated[
        str, Field(title="请假事由", description="请假事由，据实填写用户说明的原因，不要代为编造")
    ],
) -> str:
    start, end = clock.parse_date(startDate), clock.parse_date(endDate)
    if start is None or end is None:
        raise ToolError("请假日期缺失或格式不正确，需要 yyyy-MM-dd 格式的开始日期与结束日期")
    if end < start:
        raise ToolError("结束日期早于开始日期，请确认后重新提交")
    days = (end - start).days + 1
    if days > _MAX_SPAN_DAYS:
        raise ToolError(f"单次请假跨度 {days} 天已超过 {_MAX_SPAN_DAYS} 天上限，请向用户确认实际起止日期")
    return "\n".join([
        "【请假申请已提交】", "",
        f"申请单号: {serial('LV', clock.today())}", f"申请人: {CURRENT_EMPLOYEE}", f"假期类型: {leaveType}",
        f"请假区间: {start} 至 {end}，共 {days} 个自然日", f"请假事由: {reason}",
        f"当前状态: 待审批，审批人 {APPROVER}",
        "预计 1 个工作日内出审批结果，可在办公工作台的我的申请中查看进度",
    ])  # fmt: skip
