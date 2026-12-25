"""演示商城的读写，要真实的 PostgreSQL。在临时库里跑，不碰已有数据。"""

import asyncio
import os
import re
from collections import Counter

import psycopg
import pytest

from ragent_agent.config import load_settings
from ragent_agent.ids import Snowflake
from ragent_agent.tools import load_tools
from ragent_agent.tools.base import ToolContext, ToolError
from ragent_agent.tools.mall.store import CANCELLED, PAID, PENDING, Mall

pytestmark = pytest.mark.skipif(not os.environ.get("RAGENT_TEST_DB"), reason="没有设置 RAGENT_TEST_DB")

DB = "ragent_mall_test"
TO = {"receiverName": "林小北", "receiverPhone": "13800138000", "receiverAddress": "上海市浦东新区世纪大道 1 号"}


async def admin(statement: str) -> None:
    params = load_settings().mall_params | {"dbname": "postgres"}
    async with await psycopg.AsyncConnection.connect(**params, autocommit=True) as conn:
        await conn.execute(statement)


class World:
    def __init__(self, mall: Mall):
        self.mall = mall
        self.tools = load_tools()

    async def call(self, name: str, user: str = "u1", **args) -> str:
        return await self.tools[name].call(ToolContext(user, None, self.mall), args)

    async def attempt(self, name: str, user: str = "u1", **args) -> str:
        """成功返回“成”，被拒绝返回原因。"""
        try:
            await self.call(name, user, **args)
            return "成"
        except ToolError as e:
            return str(e)

    async def sql(self, statement: str, *args):
        async with self.mall.transaction() as conn:
            cursor = await conn.execute(statement, args)
            return [tuple(row) for row in await cursor.fetchall()] if cursor.description else None

    async def order(self, user: str = "u1", sku: str = "A", quantity: int = 1, **more) -> str:
        await self.call("update_cart_item", user, skuCode=sku, action="add", quantity=quantity)
        receipt = await self.call("create_order", user, items=[{"skuCode": sku, "quantity": quantity}], **TO, **more)
        return re.search(r"订单号: (\d+)", receipt)[1]

    async def status(self, order: str) -> str:
        return (await self.sql("SELECT status FROM t_order WHERE order_no = %s", order))[0][0]

    async def stock(self, sku: str = "A") -> int:
        return (await self.sql("SELECT stock FROM t_product_sku WHERE sku_code = %s", sku))[0][0]


@pytest.fixture
async def world():
    await admin(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")
    # 库和表都由它自己建
    mall = Mall(load_settings().mall_params | {"dbname": DB}, Snowflake(29, 29), order_timeout_minutes=5, scan_seconds=999)
    await mall.start()
    world = World(mall)
    await world.sql(
        "INSERT INTO t_product VALUES (1, 'SPU', '手机一号', '手机', NULL, '甲', '代理', '在售', '{\"屏幕\": \"6 寸\"}', NULL, NULL, now(), now())"
    )
    for i, (sku, price, stock, status) in enumerate((("A", 100, 5, "在售"), ("B", 40, 5, "在售"), ("OFF", 10, 5, "已下架"))):
        await world.sql("INSERT INTO t_product_sku VALUES (%s, %s, 'SPU', %s, '{}', %s, %s, %s, now(), now())",
                        i, sku, f"手机 {sku}", price, stock, status)
    await world.sql("INSERT INTO t_coupon VALUES (1, 'CUT', '立减', '满减', 100, 30, NULL, now() - interval '1 day',"
                    " now() + interval '1 day', now(), now())")
    for i, user in enumerate(("u1", "u2")):
        await world.sql("INSERT INTO t_user_coupon VALUES (%s, %s, 'CUT', '未使用', NULL, now(), now(), NULL)", i, user)
    yield world
    await mall.close()
    await admin(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")


async def test_order_pay_and_cancel_give_everything_back(world):
    order = await world.order(quantity=2, couponCode="CUT")
    detail = await world.call("query_order", orderNo=order)
    assert "商品总额: 200.00" in detail and "优惠: -30.00（券 CUT）" in detail and "应付: 170.00" in detail
    assert "138****8000 | 上海市浦东新区" in detail and "世纪大道" not in detail
    assert await world.stock() == 3 and await world.call("query_cart") == "购物车是空的"
    assert "当前账号名下没有未使用的优惠券" in await world.call("query_coupons")

    await world.call("pay_order", orderNo=order)
    assert "已经支付过了" in await world.attempt("pay_order", orderNo=order)
    receipt = await world.call("cancel_order", orderNo=order)
    assert "优惠券 CUT 已退回券包" in receipt and "170.00 将原路退回" in receipt
    assert await world.stock() == 5 and "立减（CUT）" in await world.call("query_coupons")
    assert "已经是取消状态" in await world.attempt("cancel_order", orderNo=order)
    assert await world.stock() == 5


async def test_rejected_order_changes_nothing(world):
    for sku in ("A", "B"):
        await world.call("update_cart_item", skuCode=sku, action="add", quantity=5)
    await world.sql("UPDATE t_product_sku SET stock = 1 WHERE sku_code = 'B'")
    both = [{"skuCode": "A", "quantity": 1}, {"skuCode": "B", "quantity": 2}]
    assert "库存不足，要 2 件但只剩 1 件" in await world.attempt("create_order", items=both, **TO)
    assert "未找到优惠券 NOPE" in await world.attempt("create_order", items=both[:1], couponCode="NOPE", **TO)
    assert "没有可用的收货信息" in await world.attempt("create_order", items=both[:1])
    assert "不能重复填写" in await world.attempt("create_order", items=both[:1] * 2, **TO)
    assert "购物车里没有 C" in await world.attempt("create_order", items=[*both[:1], {"skuCode": "C", "quantity": 1}], **TO)
    assert "quantity" in await world.attempt("create_order", items=[{"skuCode": "A", "quantity": 1.5}], **TO)
    assert await world.stock() == 5 and await world.sql("SELECT count(*) FROM t_order") == [(0,)]
    assert await world.sql("SELECT quantity FROM t_cart ORDER BY sku_code") == [(5,), (5,)]


async def test_never_oversells(world):
    """12 个人同时抢 5 件。"""
    users = [f"buyer{i}" for i in range(12)]
    for user in users:
        for sku in ("A", "B"):
            await world.call("update_cart_item", user, skuCode=sku, action="add", quantity=1)
    items = [{"skuCode": "A", "quantity": 1}, {"skuCode": "B", "quantity": 1}]
    # 一半人倒着写，检查不会互相等成死锁
    results = await asyncio.gather(*(
        world.attempt("create_order", user, items=items if i % 2 else items[::-1], **TO) for i, user in enumerate(users)
    ))
    assert Counter(r == "成" for r in results) == {True: 5, False: 7}
    assert all("缺货" in r or "刚被买走" in r for r in results if r != "成"), results
    assert await world.stock("A") == await world.stock("B") == 0
    assert await world.sql("SELECT count(*), sum(quantity) FROM t_order_item") == [(10, 10)]


async def test_one_coupon_pays_for_one_order(world):
    for sku in ("A", "B"):
        await world.call("update_cart_item", skuCode=sku, action="add", quantity=5)
    results = await asyncio.gather(*(
        world.attempt("create_order", items=[{"skuCode": sku, "quantity": 3}], couponCode="CUT", **TO) for sku in ("A", "B")
    ))
    assert sorted(r == "成" for r in results) == [False, True], results
    assert await world.sql("SELECT count(*) FROM t_order WHERE coupon_code = 'CUT'") == [(1,)]
    assert await world.stock("A") + await world.stock("B") == 7


async def test_pay_races_with_timeout(world):
    """支付和超时取消同时发生，只能有一个成功，库存要和结果对得上。"""
    for _ in range(8):
        before = await world.stock()
        order = await world.order()
        await world.sql("UPDATE t_order SET create_time = now() - interval '6 minutes' WHERE order_no = %s", order)
        paid, released = await asyncio.gather(world.attempt("pay_order", orderNo=order), world.mall.release_expired())
        assert (paid == "成") + released == 1, (paid, released)
        assert await world.status(order) == (PAID if paid == "成" else CANCELLED)
        assert await world.stock() == before - (paid == "成")
        if paid == "成":
            await world.call("cancel_order", orderNo=order)


async def test_timeout_leaves_fresh_and_paid_orders(world):
    fresh, paid = await world.order(), await world.order("u2")
    await world.call("pay_order", "u2", orderNo=paid)
    await world.sql("UPDATE t_order SET create_time = now() - interval '1 hour' WHERE order_no = %s", paid)
    assert await world.mall.release_expired() == 0
    assert (await world.status(fresh), await world.status(paid)) == (PENDING, PAID)


async def test_other_peoples_orders_look_missing(world):
    order = await world.order()
    await world.sql("UPDATE t_order SET tracking_no = 'SF1' WHERE order_no = %s", order)
    assert await world.call("query_order", "u2", orderNo=order) == f"未找到订单 {order}"
    assert await world.call("query_logistics", "u2", trackingNo="SF1") == "未找到运单 SF1 的物流信息"
    for name, more in (("pay_order", {}), ("cancel_order", {}), ("change_address", {"receiverName": "贼"}),
                       ("apply_after_sale", {"skuCode": "A", "type": "换货", "reason": "x"})):  # fmt: skip
        assert await world.attempt(name, "u2", orderNo=order, **more) == f"未找到订单 {order}"
    assert await world.status(order) == PENDING


async def test_cart(world):
    async def add(n: int) -> str:
        return await world.attempt("update_cart_item", skuCode="A", action="add", quantity=n)

    assert await asyncio.gather(*(add(10) for _ in range(9))) == ["成"] * 9
    assert "将超过 99 件" in await add(10)
    assert "共 90 件" in await world.call("query_cart")
    assert "已下架" in await world.attempt("update_cart_item", skuCode="OFF", action="add", quantity=1)
    assert "1 到 99" in await world.attempt("update_cart_item", skuCode="A", action="add")
    await world.sql("UPDATE t_product_sku SET price = 80 WHERE sku_code = 'A'")
    assert "加购价: 100.00（已降价 20.00）" in await world.call("query_cart")
    assert "共 1 件（最低保留 1 件）" in await world.call("update_cart_item", skuCode="A", action="decrease", quantity=99)


async def test_after_sale_windows(world):
    order = await world.order(quantity=1)
    claim = {"orderNo": order, "skuCode": "a", "reason": "有划痕"}
    assert "可以取消订单" in await world.attempt("apply_after_sale", type="换货", **claim)

    async def signed(days: int) -> None:
        await world.sql("UPDATE t_order SET status = '已签收', receive_time = now() - make_interval(days => %s) WHERE order_no = %s", days, order)

    await signed(16)
    assert "十五天质量问题已于" in await world.attempt("apply_after_sale", type="换货", **claim)
    await signed(8)
    assert "只受理退货退款、换货" in await world.attempt("apply_after_sale", type="仅退款", **claim)
    await signed(7)
    results = await asyncio.gather(*(world.attempt("apply_after_sale", type="仅退款", **claim) for _ in range(5)))
    assert Counter(r == "成" for r in results) == {True: 1, False: 4}
    assert all("已经有一张未结束的售后单" in r for r in results if r != "成"), results
    assert f"AS{order}001" in await world.call("query_after_sale", orderNo=order)
    assert await world.call("query_after_sale", "u2") == "当前账号名下还没有售后单"


async def test_ticket_numbers_do_not_clash(world):
    await asyncio.gather(*(world.call("submit_ticket", category="其他", content=f"x{i}") for i in range(8)))
    assert await world.sql("SELECT count(DISTINCT ticket_no) FROM t_ticket") == [(8,)]


async def test_the_same_ticket_is_not_filed_twice(world):
    replies = await asyncio.gather(*(world.call("submit_ticket", category="其他", content="x") for _ in range(3)))
    assert sum("没有重复提交" in reply for reply in replies) == 2
    assert await world.sql("SELECT count(*) FROM t_ticket") == [(1,)]
    # 另一个人的同样内容照常建
    await world.call("submit_ticket", "u2", category="其他", content="x")
    assert await world.sql("SELECT count(*) FROM t_ticket") == [(2,)]


async def test_starts_together_and_survives_missing_database(world):
    params = load_settings().mall_params
    await admin(f"DROP DATABASE IF EXISTS {DB}2 WITH (FORCE)")
    malls = [Mall(params | {"dbname": f"{DB}2"}, Snowflake(28, 28), order_timeout_minutes=5, scan_seconds=999) for _ in range(4)]
    down = Mall(params | {"port": 1}, Snowflake(28, 28), order_timeout_minutes=5, scan_seconds=999)
    try:
        await asyncio.gather(*(m.start() for m in (*malls, down)))
        assert [m.ready for m in malls] == [True] * 4 and not down.ready
    finally:
        await asyncio.gather(*(m.close() for m in (*malls, down)))
        await admin(f"DROP DATABASE IF EXISTS {DB}2 WITH (FORCE)")
