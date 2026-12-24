"""软件销售数据查询。"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, tool
from ragent_agent.tools.demo import seeded
from ragent_agent.tools.enterprise.tickets import PRODUCTS, REGIONS, Product, Region, describe_filters

_PEOPLE = {
    "华东": ("张三", "李四", "王五"), "华南": ("赵六", "钱七", "孙八"), "华北": ("周九", "吴十", "郑冬"),
    "西南": ("陈春", "林夏", "黄秋"), "西北": ("刘一", "杨二", "马三"),
}  # fmt: skip
_CUSTOMERS = (
    "腾讯科技", "阿里巴巴", "字节跳动", "美团点评", "京东集团", "百度在线", "网易公司", "小米科技", "华为技术", "中兴通讯",
    "用友网络", "金蝶软件", "浪潮集团", "东软集团", "科大讯飞", "三一重工", "中联重科", "格力电器", "美的集团", "海尔智家",
)  # fmt: skip
# 单笔金额（万）：起步价和浮动范围
_AMOUNTS = {"企业版": (50, 150), "专业版": (10, 40), "基础版": (1, 9)}


@dataclass(frozen=True)
class _Sale:
    region: str
    person: str
    product: str
    customer: str
    amount: float
    day: date


@tool(
    "sales_query",
    "查询软件销售数据，支持按地区、时间、产品、销售人员等维度筛选，支持汇总统计、排名、明细列表等多种查询",
    read_only=True,
)
async def sales_query(
    ctx: ToolContext,
    region: Annotated[
        Region | None, Field(description="地区筛选：华东、华南、华北、西南、西北，不填则查询全国")
    ] = None,
    period: Annotated[
        Literal["本月", "上月", "本季度", "上季度", "本年"],
        Field(description="时间段：本月、上月、本季度、上季度、本年，默认本月"),
    ] = "本月",
    product: Annotated[
        Product | None, Field(description="产品筛选：企业版、专业版、基础版，不填则查询全部产品")
    ] = None,
    salesPerson: Annotated[str | None, Field(description="销售人员姓名，不填则查询全部销售")] = None,
    queryType: Annotated[
        Literal["summary", "ranking", "detail", "trend"],
        Field(description="查询类型：summary(汇总)、ranking(排名)、detail(明细)、trend(趋势)"),
    ] = "summary",
    limit: Annotated[int, Field(description="返回记录数限制，默认10")] = 10,
) -> str:
    sales = [
        s for s in _sales(*_range(period, clock.today()))
        if region in (None, s.region) and product in (None, s.product) and salesPerson in (None, s.person)
    ]  # fmt: skip
    limit = limit if limit > 0 else 10
    title = f"【{period}{f' {region}' if region else ''}"
    if queryType == "ranking":
        ranking = list(_group(sales, lambda s: s.person).items())[:limit]
        rows = [f"第{i}名: {who} - ¥{amount:.2f} 万" for i, (who, amount) in enumerate(ranking, 1)]
        return "\n".join([f"{title} 销售排名】", "", *(rows or ["暂无销售数据"])])
    if queryType == "trend":
        weeks = sorted(_group(sales, lambda s: f"第{(s.day.day - 1) // 7 + 1}周").items())
        return "\n".join([f"{title} 销售趋势】", "", *([f"{w}: ¥{a:.2f} 万" for w, a in weeks] or ["暂无数据"])])
    if queryType == "detail":
        return _detail(sales, title, limit)
    return _summary(sales, period, {"地区": region, "产品": product, "销售": salesPerson})


def _group(sales: list[_Sale], key: Callable[[_Sale], str]) -> dict[str, float]:
    """按金额从高到低。"""
    totals: dict[str, float] = defaultdict(float)
    for sale in sales:
        totals[key(sale)] += sale.amount
    return dict(sorted(totals.items(), key=lambda item: -item[1]))


def _summary(sales: list[_Sale], period: str, filters: dict[str, str | None]) -> str:
    total = sum(s.amount for s in sales)
    lines = [
        f"【{period} 销售数据汇总】", "", *describe_filters(filters),
        f"总销售额: ¥{total:.2f} 万", f"成交订单: {len(sales)} 笔",
        f"平均单价: ¥{total / len(sales) if sales else 0:.2f} 万",
    ]  # fmt: skip
    for name, key in (("产品", lambda s: s.product), ("地区", lambda s: s.region)):
        if sales and not filters[name]:
            lines += ["", f"【按{name}分布】"]
            lines += [f"  {k}: ¥{a:.2f} 万 ({a / total * 100:.1f}%)" for k, a in _group(sales, key).items()]
    return "\n".join(lines)


def _detail(sales: list[_Sale], title: str, limit: int) -> str:
    top = sorted(sales, key=lambda s: -s.amount)[:limit]
    lines = [f"{title} 销售明细】", "", f"共 {len(sales)} 条记录，显示金额最高的 {len(top)} 条：", ""]
    for number, s in enumerate(top, 1):
        lines += [
            f"{number}. {s.customer}",
            f"   产品: {s.product} | 金额: ¥{s.amount:.2f} 万",
            f"   销售: {s.person} | 地区: {s.region} | 日期: {s.day}",
            "",
        ]
    return "\n".join(lines).strip()


def _range(period: str, today: date) -> tuple[date, date]:
    month = today.replace(day=1)
    quarter = date(today.year, (today.month - 1) // 3 * 3 + 1, 1)
    match period:
        case "上月":
            return clock.add_months(month, -1), month - timedelta(days=1)
        case "本季度":
            return quarter, today
        case "上季度":
            return clock.add_months(quarter, -3), quarter - timedelta(days=1)
        case "本年":
            return date(today.year, 1, 1), today
        case _:
            return month, today


@lru_cache(maxsize=8)
def _sales(start: date, end: date) -> tuple[_Sale, ...]:
    rng = seeded("sales", start)
    sales: list[_Sale] = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        for _ in range(3 + rng.randrange(6)):
            region = rng.choice(REGIONS)
            person, product = rng.choice(_PEOPLE[region]), rng.choice(PRODUCTS)
            customer = f"{rng.choice(_CUSTOMERS)}{day.day}"
            base, spread = _AMOUNTS[product]
            sales.append(_Sale(region, person, product, customer, round(base + rng.random() * spread, 2), day))
    return tuple(sales)
