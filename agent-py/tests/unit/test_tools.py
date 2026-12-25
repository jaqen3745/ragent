"""工具的声明、参数检查，以及不用数据库的工具。"""

import contextlib
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated, Literal

import httpx
import pytest
from pydantic import Field
from pydantic_ai.exceptions import ToolFailed

from ragent_agent.agent.business import BusinessTools, LocalTool
from ragent_agent.agent.mcp import CALL_FAILED, McpServers
from ragent_agent.tools import base, clock, load_tools
from ragent_agent.tools.base import ToolContext, ToolError, tool
from ragent_agent.tools.mall import coupons, text

READY, DOWN = SimpleNamespace(ready=True), SimpleNamespace(ready=False)


@pytest.fixture
def scratch(monkeypatch):
    """测试里声明的工具不留到别处。"""
    monkeypatch.setattr(base, "_tools", {})


async def call(name: str, http=None, **args) -> str:
    return await load_tools()[name].call(ToolContext("u1", http, READY), args)


# ---------------------------------------------------------------- 声明
async def test_declared_from_signature(scratch):
    @tool("demo", "演示", read_only=False)
    async def demo(
        ctx: ToolContext,
        city: Annotated[str, Field(title="城市", description="城市名")],
        kind: Annotated[Literal["a", "b"], Field(description="类型")] = "a",
        limit: Annotated[int | None, Field(description="条数")] = None,
    ) -> str:
        return f"{ctx.user_id} {city} {kind} {limit}"

    declared = base.registered()["demo"]
    assert declared.schema == {
        "type": "object",
        "properties": {
            "city": {"type": "string", "title": "城市", "description": "城市名"},
            "kind": {"type": "string", "enum": ["a", "b"], "default": "a", "description": "类型"},
            "limit": {"type": "integer", "description": "条数"},
        },
        "required": ["city"],
        "additionalProperties": False,
    }
    ctx = ToolContext("u1", None, None)
    # 空字符串、null、多余的参数都当没给
    assert await declared.call(ctx, {"city": " 杭州 ", "kind": "", "limit": None, "extra": 1}) == "u1 杭州 a None"
    with pytest.raises(ToolError, match="缺少 city（城市），城市名"):
        await declared.call(ctx, {"city": " "})
    with pytest.raises(ToolError, match="kind 只能是 a、b"):
        await declared.call(ctx, {"city": "杭州", "kind": "c"})


def test_every_parameter_needs_a_description(scratch):
    with pytest.raises(ValueError, match="参数 city 没有写说明"):

        @tool("demo", "演示", read_only=True)
        async def demo(ctx: ToolContext, city: str) -> str:
            return city


def test_all_tools_load():
    tools = load_tools()
    assert len(tools) == 24
    writes = {name for name, t in tools.items() if not t.read_only}
    assert writes == {
        "leave_submit", "asset_renewal_submit", "meeting_room_book", "update_cart_item", "create_order", "pay_order",
        "cancel_order", "change_address", "apply_after_sale", "submit_ticket",
    }  # fmt: skip
    # 确认卡片按 title 显示字段名，写操作的每个参数都要有
    for name in writes:
        assert all(spec.get("title") for spec in tools[name].schema["properties"].values()), name


async def test_unavailable_tools_are_hidden(monkeypatch):
    monkeypatch.delenv("YDC_API_KEY", raising=False)
    servers = McpServers([])
    names = set(await BusinessTools(load_tools(), None, READY, servers).discover())
    assert "query_order" in names and "youcom_search" not in names
    monkeypatch.setenv("YDC_API_KEY", "k")
    names = set(await BusinessTools(load_tools(), None, DOWN, servers).discover())
    assert {"weather_query", "youcom_search"} <= names and "query_order" not in names


async def test_own_tool_wins_over_remote():
    class Remote(McpServers):
        async def discover(self):
            return {"weather_query": "远端", "other": "远端"}

    found = await BusinessTools(load_tools(), None, READY, Remote([])).discover()
    assert isinstance(found["weather_query"], LocalTool) and found["other"] == "远端"


async def test_only_tool_errors_reach_the_model(scratch):
    @tool("demo", "演示", read_only=True)
    async def demo(ctx: ToolContext, how: Annotated[str, Field(description="怎么失败")]) -> str:
        raise ToolError("换个日期再试") if how == "说明" else RuntimeError("postgres://user:pw@10.0.0.1")

    local = LocalTool(base.registered()["demo"], None, READY)
    with pytest.raises(ToolFailed, match="换个日期再试"):
        await local.call({"how": "说明"}, "u1")
    with pytest.raises(ToolFailed) as failed:
        await local.call({"how": "崩溃"}, "u1")
    assert str(failed.value) == CALL_FAILED


# ---------------------------------------------------------------- 通用和企业助手
async def test_date_and_weather(monkeypatch):
    monkeypatch.setattr(clock, "today", lambda: date(2026, 7, 1))
    assert "时区: UTC" in await call("current_date", timezone="UTC")
    with pytest.raises(ToolError, match="无效的时区"):
        await call("current_date", timezone="火星")
    today = await call("weather_query", city="杭州")
    assert today == await call("weather_query", city="杭州") and "2026年07月01日" in today
    assert (await call("weather_query", city="杭州", queryType="forecast", days=99)).count("📅") == 7
    with pytest.raises(ToolError, match="暂不支持"):
        await call("weather_query", city="纽约")


async def test_web_search(monkeypatch):
    monkeypatch.setenv("YDC_API_KEY", "secret")
    seen = []

    def reply(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "坏" in request.url.params["query"]:
            return httpx.Response(401, text="账号 123 无效")
        web = [{"title": "甲", "url": "http://a", "description": "说明"}, {"title": "乙", "snippets": ["片段"]}]
        return httpx.Response(200, json={"results": {"web": web, "news": [{"title": "丙"}]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
        found = await call("youcom_search", http, query="新闻", count=2, freshness="day")
        assert found == "检索完成，共 2 条结果：\n\n1. 甲\n   链接: http://a\n   摘录: 说明\n\n2. 乙\n   摘录: 片段"
        assert seen[0].headers["X-API-Key"] == "secret" and dict(seen[0].url.params)["freshness"] == "day"
        with pytest.raises(ToolError) as failed:
            await call("youcom_search", http, query="坏")
        assert "401" in str(failed.value) and "123" not in str(failed.value)


async def test_booking_agrees_with_query():
    """查到空闲的能订上，查到占用的订不上。"""
    for day in range(1, 29):
        when = {"date": f"2027-01-{day:02d}", "startTime": "10:00", "endTime": "11:00"}
        listed = await call("meeting_room_query", **when)
        block = listed.split("ID: A701")[1].split("ID:")[0]
        booking = call("meeting_room_book", roomId="A701", topic="周会", **when)
        if "空闲，可预订" in block:
            assert "预订成功" in await booking
        else:
            with pytest.raises(ToolError, match="已被占用"):
                await booking


async def test_leave_rules():
    day = {"leaveType": "年假", "reason": "回家"}
    assert "共 2 个自然日" in await call("leave_submit", startDate="2026-12-28", endDate="2026-12-29", **day)
    for start, end, why in (("下周", "2026-12-29", "格式"), ("2026-12-29", "2026-12-28", "早于"), ("2026-01-01", "2026-03-01", "上限")):
        with pytest.raises(ToolError, match=why):
            await call("leave_submit", startDate=start, endDate=end, **day)
    assert await call("leave_query", employeeName="李雷") == await call("leave_query", employeeName="李雷")


def test_add_months_clamps_to_month_end():
    assert clock.add_months(date(2026, 3, 31), -1) == date(2026, 2, 28)
    assert clock.add_months(date(2026, 1, 15), -3) == date(2025, 10, 15)


# ---------------------------------------------------------------- 商城的规则
def coupon(**changes):
    now = clock.now()
    fields = {
        "held_status": "未使用", "valid_from": now - timedelta(days=1), "valid_to": now + timedelta(days=1),
        "type": "满减", "threshold": Decimal(300), "discount_value": Decimal(50), "category": None,
    }  # fmt: skip
    return SimpleNamespace(**(fields | changes))


@pytest.mark.parametrize(
    "changes, amount, by_category, usable, discount",
    [
        ({}, "300", {}, True, "50"),
        ({}, "299.99", {}, False, "0"),
        ({"held_status": "已使用"}, "300", {}, False, "0"),
        ({"valid_to": clock.now() - timedelta(seconds=1)}, "300", {}, False, "0"),
        ({"valid_from": clock.now() + timedelta(days=1)}, "300", {}, False, "0"),
        # 满减封顶在合计，折扣只折适用的品类
        ({"threshold": Decimal(0), "discount_value": Decimal(500)}, "80", {}, True, "80"),
        ({"type": "折扣", "discount_value": Decimal("0.90"), "category": "手机"}, "5000", {"手机": Decimal(1000)}, True, "100"),
        ({"category": "手机"}, "5000", {"手机": Decimal(200), "配件": Decimal(4800)}, False, "0"),
        ({"category": "手机"}, "5000", {"配件": Decimal(5000)}, False, "0"),
        ({"category": "手机"}, "5000", {}, True, "50"),
    ],
)
def test_coupon_rules(changes, amount, by_category, usable, discount):
    verdict = coupons.judge(coupon(**changes), Decimal(amount), by_category)
    assert (verdict.usable, verdict.discount) == (usable, Decimal(discount)), verdict.reason


def test_masking():
    assert [text.mask_phone(p) for p in ("13800138000", "12345", "1", None)] == ["138****8000", "1***5", "1", "-"]
    assert text.mask_address("上海市浦东新区张江高科技园区 1 号") == "上海市浦东新区"
    assert text.mask_address("某个写不清楚的地方") == "某个写不清楚"


def test_return_window_counts_calendar_days():
    # 当天 23:59 签收也从次日起算
    signed = datetime(2026, 9, 1, 23, 59, tzinfo=clock.ZONE)
    assert "七天无理由 2026-09-08 24:00 截止（今天是最后一天）" in text.return_window(signed, date(2026, 9, 8))
    assert "七天无理由已于 2026-09-08 截止；十五天质量问题 2026-09-16" in text.return_window(signed, date(2026, 9, 9))
    assert "十五天质量问题已于 2026-09-16 截止" in text.return_window(signed, date(2026, 9, 17))


# ---------------------------------------------------------------- 商城
@pytest.mark.parametrize("raw", ["手机:3999,耳机:1200", "手机: 3999， 耳机 ：1200", "手机:3,999,耳机:¥1200元"])
def test_category_amounts_survive_the_way_models_write_them(raw):
    assert coupons._parse_amounts(raw) == {"手机": Decimal(3999), "耳机": Decimal(1200)}


def test_the_cart_subtotal_line_can_be_copied_as_is():
    assert coupons._parse_amounts("手机:3999.00,耳机:1200.00") == {"手机": Decimal("3999.00"), "耳机": Decimal("1200.00")}


@pytest.mark.parametrize("raw", ["手机 999", "手机:九百"])
def test_unreadable_category_amounts_are_refused(raw):
    with pytest.raises(ToolError, match="认不出"):
        coupons._parse_amounts(raw)


@pytest.mark.parametrize(("phone", "address", "problem"), [
    ("138****5678", None, "手机号"), (None, "浦东新区", "地址太短"),
])
async def test_orders_refuse_masked_receivers(phone, address, problem):
    # 查到打码值就挡住，不用连库
    with pytest.raises(ToolError, match=problem):
        await call("create_order", items=[{"skuCode": "A", "quantity": 1}], receiverPhone=phone, receiverAddress=address)


async def test_removing_what_is_not_in_the_cart_is_not_reported_as_done():
    class Conn:
        async def execute(self, sql, params):
            return SimpleNamespace(rowcount=1 if params[1] == "A" else 0)

    @contextlib.asynccontextmanager
    async def transaction():
        yield Conn()

    context = ToolContext("u1", None, SimpleNamespace(ready=True, transaction=transaction))
    remove = load_tools()["update_cart_item"].call
    assert "已移除" in await remove(context, {"skuCode": "A", "action": "remove"})
    with pytest.raises(ToolError, match="没有移除"):
        await remove(context, {"skuCode": "B", "action": "remove"})


async def test_an_identical_open_ticket_is_not_filed_again():
    filed = []

    class Cursor:
        def __init__(self, row=None):
            self.row = row

        async def fetchone(self):
            return self.row

    class Conn:
        async def execute(self, sql, params=()):
            if sql.startswith("SELECT ticket_no"):
                return Cursor(next((SimpleNamespace(ticket_no=t[0]) for t in filed if t[1:] == params), None))
            if sql.startswith("SELECT count"):
                return Cursor((len(filed),))
            if sql.startswith("INSERT"):
                _, number, user, category, content = params
                filed.append((number, user, category, content))
            return Cursor()

    @contextlib.asynccontextmanager
    async def transaction():
        yield Conn()

    mall = SimpleNamespace(ready=True, transaction=transaction, next_id=lambda: 1)
    submit = load_tools()["submit_ticket"].call
    args = {"category": "其他", "content": "屏幕有亮点"}
    first = await submit(ToolContext("u1", None, mall), args)
    again = await submit(ToolContext("u1", None, mall), args)
    assert "已提交" in first and "没有重复提交" in again and filed[0][0] in again
    await submit(ToolContext("u2", None, mall), args)
    await submit(ToolContext("u1", None, mall), args | {"content": "充不进电"})
    assert len(filed) == 3
