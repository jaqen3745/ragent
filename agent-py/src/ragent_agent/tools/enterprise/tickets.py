"""客户技术支持工单查询。"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, tool
from ragent_agent.tools.demo import seeded

Region = Literal["华东", "华南", "华北", "西南", "西北"]
Product = Literal["企业版", "专业版", "基础版"]

REGIONS = ("华东", "华南", "华北", "西南", "西北")
PRODUCTS = ("企业版", "专业版", "基础版")
_PRIORITIES = ("紧急", "高", "中", "低")
_STATUSES = ("待处理", "处理中", "已解决", "已关闭")
_CATEGORIES = ("功能异常", "性能问题", "安装部署", "使用咨询", "数据问题", "权限问题")
_CUSTOMERS = {
    "华东": ("腾讯科技", "阿里巴巴", "字节跳动", "网易公司"),
    "华南": ("美团点评", "京东集团", "小米科技", "格力电器"),
    "华北": ("百度在线", "华为技术", "中兴通讯", "用友网络"),
    "西南": ("科大讯飞", "金蝶软件", "三一重工", "中联重科"),
    "西北": ("浪潮集团", "东软集团", "美的集团", "海尔智家"),
}
_ENGINEERS = {region: (f"工程师{code}1", f"工程师{code}2") for region, code in zip(REGIONS, "ABCDE", strict=True)}
_ISSUES = (
    "系统登录后页面白屏无法操作", "报表导出功能超时失败", "用户权限配置不生效", "数据同步延迟超过预期",
    "批量导入数据格式校验异常", "API接口调用返回500错误", "定时任务未按计划执行", "搜索功能结果不准确",
    "通知消息无法正常推送", "文件上传大小限制配置无效", "仪表盘数据展示不一致", "多租户数据隔离存在问题",
    "审批流程节点卡住无法流转", "移动端页面适配显示异常", "数据备份任务执行失败",
)  # fmt: skip


@dataclass(frozen=True)
class _Ticket:
    id: str
    region: str
    customer: str
    product: str
    title: str
    category: str
    engineer: str
    created: date
    priority: str
    status: str

    @property
    def done(self) -> bool:
        return self.status in ("已解决", "已关闭")


@tool(
    "ticket_query",
    "查询客户技术支持工单数据，支持按地区、状态、优先级、产品、客户等维度筛选，支持汇总概览、工单列表、统计分析等多种查询",
    read_only=True,
)
async def ticket_query(
    ctx: ToolContext,
    region: Annotated[
        Region | None, Field(description="地区筛选：华东、华南、华北、西南、西北，不填则查询全国")
    ] = None,
    status: Annotated[
        Literal["待处理", "处理中", "已解决", "已关闭"] | None,
        Field(description="工单状态筛选：待处理、处理中、已解决、已关闭，不填则查询全部状态"),
    ] = None,
    priority: Annotated[
        Literal["紧急", "高", "中", "低"] | None,
        Field(description="优先级筛选：紧急、高、中、低，不填则查询全部优先级"),
    ] = None,
    product: Annotated[
        Product | None, Field(description="产品筛选：企业版、专业版、基础版，不填则查询全部产品")
    ] = None,
    customerName: Annotated[str | None, Field(description="客户名称关键字，支持模糊匹配")] = None,
    queryType: Annotated[
        Literal["summary", "list", "stats"],
        Field(description="查询类型：summary(汇总概览)、list(工单列表)、stats(统计分析)"),
    ] = "summary",
    limit: Annotated[int, Field(description="返回记录数限制，默认10")] = 10,
) -> str:
    found = [
        t for t in _tickets(clock.today())
        if region in (None, t.region) and status in (None, t.status) and priority in (None, t.priority)
        and product in (None, t.product) and (customerName is None or customerName in t.customer)
    ]  # fmt: skip
    if queryType == "list":
        return _list(found, limit if limit > 0 else 10)
    if queryType == "stats":
        return _stats(found)
    return _summary(found, {"地区": region, "状态": status, "优先级": priority, "产品": product})


def describe_filters(filters: dict[str, str | None]) -> list[str]:
    used = [f"{name}: {value}" for name, value in filters.items() if value]
    return ["筛选条件: " + "，".join(used), ""] if used else []


def _summary(tickets: list[_Ticket], filters: dict[str, str | None]) -> str:
    by_status = Counter(t.status for t in tickets)
    lines = ["【客户工单汇总概览】", "", *describe_filters(filters), f"工单总数: {len(tickets)} 个", "", "【状态分布】"]
    lines += [f"  {status}: {by_status[status]} 个" for status in _STATUSES]
    lines.append("")
    if tickets:
        lines.append(f"解决率: {sum(t.done for t in tickets) * 100 / len(tickets):.1f}%")
    urgent, high = (sum(t.priority == p for t in tickets) for p in ("紧急", "高"))
    if urgent + high:
        lines += ["", f"⚠ 紧急/高优先级工单: {urgent + high} 个（紧急 {urgent}，高 {high}）"]
    for name, key in (("产品", "product"), ("地区", "region")):
        if tickets and not filters[name]:
            lines += ["", f"【按{name}分布】"]
            lines += [f"  {k}: {n} 个" for k, n in Counter(getattr(t, key) for t in tickets).most_common()]
    return "\n".join(lines).strip()


def _list(tickets: list[_Ticket], limit: int) -> str:
    newest = sorted(tickets, key=lambda t: t.created, reverse=True)
    shown = sorted(newest, key=lambda t: _PRIORITIES.index(t.priority))[:limit]
    lines = [f"【工单列表】共 {len(tickets)} 条，显示 {len(shown)} 条（按优先级排序）", ""]
    for number, t in enumerate(shown, 1):
        lines += [
            f"{number}. [{t.id}] {t.title}",
            f"   客户: {t.customer} | 产品: {t.product} | 地区: {t.region}",
            f"   优先级: {t.priority} | 状态: {t.status} | 分类: {t.category}",
            f"   处理人: {t.engineer} | 创建时间: {t.created}",
            "",
        ]
    return "\n".join(lines).strip()


def _stats(tickets: list[_Ticket]) -> str:
    if not tickets:
        return "【工单统计分析】\n\n暂无工单数据"
    lines = ["【工单统计分析】", "", "【问题分类统计】"]
    for category, n in Counter(t.category for t in tickets).most_common():
        lines.append(f"  {category}: {n} 个 ({n * 100 / len(tickets):.1f}%)")
    lines += ["", "【各产品解决率】"]
    for product in PRODUCTS:
        if mine := [t for t in tickets if t.product == product]:
            done = sum(t.done for t in mine)
            lines.append(f"  {product}: {done * 100 / len(mine):.1f}% ({done}/{len(mine)})")
    lines += ["", "【处理人工单量排名】"]
    lines += [f"  {who}: {n} 个待处理" for who, n in Counter(t.engineer for t in tickets if not t.done).most_common(5)]
    return "\n".join(lines).strip()


@lru_cache(maxsize=1)
def _tickets(today: date) -> tuple[_Ticket, ...]:
    """最近 30 天的工作日，每天 2～6 张，越早的越可能已经处理完。"""
    rng = seeded("tickets", today)
    tickets: list[_Ticket] = []
    for ago in range(30):
        day = today - timedelta(days=ago)
        if day.weekday() >= 5:
            continue
        for _ in range(2 + rng.randrange(5)):
            region = rng.choice(REGIONS)
            customer, product = rng.choice(_CUSTOMERS[region]), rng.choice(PRODUCTS)
            title, category = rng.choice(_ISSUES), rng.choice(_CATEGORIES)
            engineer = rng.choice(_ENGINEERS[region])
            priority = _pick(rng.randrange(100), (5, "紧急"), (20, "高"), (60, "中"), (100, "低"))
            dice = rng.randrange(100)
            if ago > 7:
                status = _pick(dice, (80, "已关闭"), (100, "已解决"))
            elif ago > 3:
                status = _pick(dice, (30, "已解决"), (60, "已关闭"), (85, "处理中"), (100, "待处理"))
            else:
                status = _pick(dice, (35, "待处理"), (70, "处理中"), (90, "已解决"), (100, "已关闭"))
            tickets.append(_Ticket(
                f"TK-{today:%Y%m}-{len(tickets) + 1:04d}", region, customer, product, title, category, engineer,
                day, priority, status,
            ))  # fmt: skip
    return tuple(tickets)


def _pick(dice: int, *steps: tuple[int, str]) -> str:
    return next(value for limit, value in steps if dice < limit)
