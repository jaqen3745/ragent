"""IT 资产查询和换新工单。"""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, ToolError, tool
from ragent_agent.tools.demo import seeded, serial
from ragent_agent.tools.enterprise.leave import APPROVER, CURRENT_EMPLOYEE
from ragent_agent.tools.enterprise.tickets import describe_filters

_LOCATIONS = ("西溪园区A楼7F", "西溪园区B楼3F", "紫金港园区C楼5F", "居家办公")
# 换新工单只认这个格式，逼模型先查再提，不能凭对话内容编号码
_ASSET_NO = re.compile(r"IT-(NB|PC|MT|DK|HD|MP)-\d{4}-\d{4}")


@dataclass(frozen=True)
class _Kind:
    code: str
    # 服役满这么多个月可以换新
    limit_months: int
    models: tuple[str, ...]


_KINDS = {
    "笔记本电脑": _Kind("NB", 48, ("ThinkPad X1 Carbon 32G/1T", "MacBook Pro 14 32G/1T", "Dell XPS 15 32G/1T")),
    "台式机": _Kind("PC", 60, ("Dell OptiPlex 7010 16G/512G", "Lenovo ThinkCentre M720 16G/512G")),
    "显示器": _Kind("MT", 72, ("Dell U2723QE 27 寸", "LG 27UP850 27 寸", "AOC Q24V4 24 寸")),
    "扩展坞": _Kind("DK", 36, ("Dell WD19S 130W", "Lenovo ThinkPad Hybrid Dock")),
    "移动硬盘": _Kind("HD", 36, ("Samsung T7 1T", "WD Elements 2T")),
    "测试手机": _Kind("MP", 36, ("小米 13 测试机", "华为 Mate 60 测试机", "iPhone 14 测试机")),
}


@dataclass(frozen=True)
class _Asset:
    no: str
    category: str
    model: str
    status: str
    received: date
    location: str
    served: int

    @property
    def limit(self) -> int:
        return _KINDS[self.category].limit_months

    @property
    def renewable(self) -> bool:
        return self.served >= self.limit


@tool(
    "asset_query",
    "查询员工名下的公司 IT 资产，包括笔记本电脑、台式机、显示器、扩展坞等，支持按类别和状态筛选，"
    "可返回资产汇总、资产明细以及是否达到换新年限",
    read_only=True,
)
async def asset_query(
    ctx: ToolContext,
    employeeName: Annotated[str | None, Field(description="员工姓名或工号，不填则查询当前登录员工")] = None,
    assetType: Annotated[
        Literal["笔记本电脑", "台式机", "显示器", "扩展坞", "移动硬盘", "测试手机"] | None,
        Field(description="资产类别筛选：笔记本电脑、台式机、显示器、扩展坞、移动硬盘、测试手机，不填则查询全部类别"),
    ] = None,
    status: Annotated[
        Literal["在用", "维修中", "借用中", "待归还"] | None,
        Field(description="资产状态筛选：在用、维修中、借用中、待归还，不填则查询全部状态"),
    ] = None,
    queryType: Annotated[
        Literal["summary", "list", "renewal"],
        Field(description="查询类型：summary(名下资产汇总)、list(资产明细)、renewal(换新资格检查)"),
    ] = "summary",
    limit: Annotated[int, Field(description="返回记录数限制，默认20")] = 20,
) -> str:
    name = employeeName or CURRENT_EMPLOYEE
    assets = [
        a for a in _assets(name, clock.today()) if assetType in (None, a.category) and status in (None, a.status)
    ]
    if queryType == "renewal":
        return _renewal(assets, name)
    title = "汇总" if queryType == "summary" else "明细"
    head = [f"【{name} 名下 IT 资产{title}】", "", *describe_filters({"类别": assetType, "状态": status})]
    if not assets:
        return "\n".join([*head, "名下暂无符合条件的资产记录"])
    body = _summary(assets) if queryType == "summary" else _list(assets, limit if limit > 0 else 20)
    return "\n".join([*head, *body]).strip()


def _summary(assets: list[_Asset]) -> list[str]:
    by_status = "，".join(f"{k} {n} 件" for k, n in sorted(Counter(a.status for a in assets).items()))
    lines = [f"资产总数: {len(assets)} 件", f"状态分布: {by_status}", "", "【按类别】"]
    lines += [f"  {k}: {n} 件" for k, n in sorted(Counter(a.category for a in assets).items())]
    lines += ["", "【资产清单】"]
    lines += [f"  {a.no} | {a.category} | {a.status} | 领用于 {a.received} | 已服役 {_months(a.served)}" for a in assets]
    due = [f"{a.category} {a.no}" for a in assets if a.renewable]
    tip = f"  已达服役年限: {len(due)} 件（{'、'.join(due)}）" if due else "  名下资产均未达到服役年限"
    return [*lines, "", "【换新提示】", tip]


def _list(assets: list[_Asset], limit: int) -> list[str]:
    shown = assets[:limit]
    lines = [f"共 {len(assets)} 件，显示 {len(shown)} 件：", ""]
    for number, a in enumerate(shown, 1):
        lines += [
            f"{number}. {a.no} | {a.category}",
            f"   机型: {a.model} | 状态: {a.status}",
            f"   领用日期: {a.received} | 已服役: {_months(a.served)} | 服役年限: {a.limit // 12} 年"
            + ("（已达）" if a.renewable else ""),
            f"   使用地点: {a.location}",
            "",
        ]
    return lines


def _renewal(assets: list[_Asset], name: str) -> str:
    lines = [f"【{name} 资产换新资格检查】", ""]
    if not assets:
        return "\n".join([*lines, "名下暂无资产记录"])
    for a in assets:
        verdict = "已达年限，可提交换新工单" if a.renewable else f"距可申请还有 {a.limit - a.served} 个月"
        lines += [f"{a.no} | {a.category} | {a.model}",
                  f"   已服役 {_months(a.served)}，服役年限 {a.limit // 12} 年，{verdict}"]
    return "\n".join([*lines, "", "本结果仅为年限判定，换新还需本人提交工单并经直属经理审批"])


def _months(months: int) -> str:
    years, rest = divmod(months, 12)
    return " ".join(part for part in (f"{years} 年" if years else "", f"{rest} 个月" if rest or not years else "") if part)


def _assets(name: str, today: date) -> list[_Asset]:
    rng = seeded("assets", name)
    location = rng.choice(_LOCATIONS)

    def asset(category: str, months: int, status: str = "在用") -> _Asset:
        model = rng.choice(_KINDS[category].models)
        received = clock.add_months(today, -months) - timedelta(days=rng.randrange(28))
        served = (today.year - received.year) * 12 + today.month - received.month - (today.day < received.day)
        no = f"IT-{_KINDS[category].code}-{received.year}-{1 + rng.randrange(9999):04d}"
        return _Asset(no, category, model, status, received, location, served)

    assets = [
        asset("笔记本电脑", 49 + rng.randrange(11)),
        asset("显示器", 18 + rng.randrange(24)),
        asset("扩展坞", 18 + rng.randrange(15)),
    ]
    if rng.getrandbits(1):
        assets.append(asset("移动硬盘", 38 + rng.randrange(12)))
    if rng.getrandbits(1):
        assets.append(asset("测试手机", 8 + rng.randrange(20), "借用中"))
    return sorted(assets, key=lambda a: a.received)


@tool(
    "asset_renewal_submit",
    "为当前登录员工提交 IT 资产换新工单，提交后进入直属经理与 IT 资产管理员审批流程。"
    "本工具会产生真实业务副作用，资产编号必须先经名下资产查询确认，换新资格可用该查询的换新资格检查判定",
    read_only=False,
)
async def asset_renewal_submit(
    ctx: ToolContext,
    assetNo: Annotated[
        str, Field(title="资产编号", description="待换新的资产编号，如 IT-NB-2021-0473，需取自名下资产查询结果")
    ],
    reason: Annotated[
        Literal["已达服役年限", "性能不足", "硬件故障", "损坏遗失"],
        Field(title="换新原因", description="换新原因：已达服役年限、性能不足、硬件故障、损坏遗失"),
    ],
    expectedModel: Annotated[
        str | None, Field(title="期望机型", description="期望机型，用户未指定则留空，不要代为推荐")
    ] = None,
    remark: Annotated[
        str | None, Field(title="补充说明", description="补充说明，如故障现象，用户未提及则留空")
    ] = None,
) -> str:
    number = assetNo.upper()
    if not _ASSET_NO.fullmatch(number):
        raise ToolError(f"资产编号 {number} 格式不正确，正确形如 IT-NB-2021-0473，请先用名下资产查询取得真实编号")
    lines = [
        "【资产换新工单已提交】", "",
        f"工单号: {serial('AR', clock.today())}", f"申请人: {CURRENT_EMPLOYEE}", f"资产编号: {number}",
        f"换新原因: {reason}", f"期望机型: {expectedModel or '未指定，由 IT 按标准配置分配'}",
    ]  # fmt: skip
    if remark:
        lines.append(f"补充说明: {remark}")
    return "\n".join([
        *lines, f"当前状态: 待审批，审批人 {APPROVER}",
        "经理通过后转 IT 资产管理员配机，原设备需在新机到位后 5 个工作日内归还",
    ])  # fmt: skip
