"""购物车。"""

from collections import defaultdict
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import Field

from ragent_agent.tools.base import ToolContext, ToolError, tool
from ragent_agent.tools.mall import text
from ragent_agent.tools.mall.text import ON_SALE, money

LINES = (
    "SELECT c.sku_code, c.quantity, c.added_price, c.create_time, s.name AS sku_name, s.price, s.stock, s.status,"
    " p.category FROM t_cart c JOIN t_product_sku s ON s.sku_code = c.sku_code"
    " JOIN t_product p ON p.spu_code = s.spu_code WHERE c.user_id = %s"
)
_MAX_QUANTITY = 99


@tool(
    "query_cart",
    "查询当前登录用户的购物车，返回每件商品的型号、数量、加购价、现价、价差、库存情况，"
    "以及按品类的小计和合计金额；小计与合计按全车现价计算，含当前不可结算的商品",
    read_only=True,
)
async def query_cart(ctx: ToolContext) -> str:
    async with ctx.mall.transaction() as conn:
        items = await (await conn.execute(f"{LINES} ORDER BY c.create_time DESC", (ctx.user_id,))).fetchall()
    if not items:
        return "购物车是空的"
    # 种数和件数都报，只报行数会被读成总件数
    lines = [f"【购物车 {len(items)} 种商品，共 {sum(i.quantity for i in items)} 件】"]
    by_category: dict[str, Decimal] = defaultdict(Decimal)
    unavailable = 0
    for number, item in enumerate(items, 1):
        subtotal = item.price * item.quantity
        by_category[item.category] += subtotal
        buyable = item.status == ON_SALE and item.stock >= item.quantity
        unavailable += not buyable
        lines += [
            "", f"{number}. {item.sku_name}（{item.sku_code}）×{item.quantity}",
            f"   品类: {item.category} | 现价: {money(item.price)} | 小计: {money(subtotal)}",
            f"   加购价: {money(item.added_price)}{_price_change(item)}",
            f"   库存: {text.stock_label(item.status, item.stock)}{'' if buyable else '（当前不可结算）'}",
            f"   加购时间: {text.date_time(item.create_time)}",
        ]  # fmt: skip
    lines += ["", f"合计（按现价）: {money(sum(by_category.values()))}"]
    # 排成“手机:3999.00,耳机:1200.00”，优惠券试算可以整行照抄
    lines.append("品类小计: " + ",".join(f"{k}:{money(v)}" for k, v in sorted(by_category.items())))
    if unavailable:
        lines.append(f"提示: 有 {unavailable} 件商品当前不可结算；下单可以只选其余商品，"
                     "库存不足的可按库存以内的数量购买，不需要先从购物车移除")
    return "\n".join(lines)


def _price_change(item: Any) -> str:
    diff = item.price - item.added_price
    if diff == 0:
        return "（价格未变）"
    return f"（{'已降价' if diff < 0 else '已涨价'} {money(abs(diff))}）"


@tool(
    "update_cart_item",
    "修改当前登录用户的购物车。add：没有则新增，已有则累加，总数最多 99，超限不修改；"
    "decrease：减少指定件数，最低保留 1 件；remove：直接移除商品。"
    "新增、减少的 quantity 是本次变化量，不是最终总数。增减结果不确定时先查购物车，不要直接重试。已下架商品不能新增",
    read_only=False,
)
async def update_cart_item(
    ctx: ToolContext,
    skuCode: Annotated[str, Field(title="商品型号", description="商品 SKU 编码，来自商品查询或购物车查询")],
    action: Annotated[
        Literal["add", "decrease", "remove"], Field(title="操作", description="add 新增，decrease 减少，remove 移除")
    ],
    quantity: Annotated[
        int | None,
        Field(title="增减数量", description="新增或减少时必填，表示本次增减件数，须为 1 到 99 的整数；移除时不用填"),
    ] = None,
) -> str:
    mine = (ctx.user_id, skuCode)
    async with ctx.mall.transaction() as conn:
        if action == "remove":
            deleted = await conn.execute("DELETE FROM t_cart WHERE user_id = %s AND sku_code = %s", mine)
            if deleted.rowcount == 0:
                raise ToolError(f"购物车中没有 {skuCode}，没有移除任何商品。先查购物车确认商品编码")
            return f"已移除商品，购物车中不再包含 {skuCode}"
        if quantity is None or not 1 <= quantity <= _MAX_QUANTITY:
            raise ToolError(f"增减数量必须是 1 到 {_MAX_QUANTITY} 之间的整数")
        if action == "decrease":
            row = await (await conn.execute(
                "UPDATE t_cart SET quantity = GREATEST(quantity - %s, 1), update_time = now()"
                " WHERE user_id = %s AND sku_code = %s RETURNING quantity", (quantity, *mine),
            )).fetchone()  # fmt: skip
            if row is None:
                raise ToolError(f"购物车中没有 {skuCode}，无法减少")
            return f"已调整 {skuCode} 的数量，这款商品在购物车中共 {row.quantity} 件（最低保留 1 件）"
        product = await (await conn.execute(
            "SELECT name, price, stock, status FROM t_product_sku WHERE sku_code = %s", (skuCode,)
        )).fetchone()  # fmt: skip
        if product is None or product.status != ON_SALE:
            raise ToolError(f"商品不存在或已下架，无法加入购物车：{skuCode}")
        # 一条语句里累加，并发加购不会丢。已有的保留最初的加购价和时间，降价了多少才算得出来
        row = await (await conn.execute(
            "INSERT INTO t_cart (id, user_id, sku_code, quantity, added_price, create_time, update_time)"
            " VALUES (%s, %s, %s, %s, %s, now(), now()) ON CONFLICT (user_id, sku_code)"
            " DO UPDATE SET quantity = t_cart.quantity + EXCLUDED.quantity, update_time = now()"
            " WHERE t_cart.quantity + EXCLUDED.quantity <= %s RETURNING quantity",
            (ctx.mall.next_id(), *mine, quantity, product.price, _MAX_QUANTITY),
        )).fetchone()  # fmt: skip
        if row is None:
            raise ToolError(f"加入后同款商品将超过 {_MAX_QUANTITY} 件，本次未加入")
    result = (
        f"已加入购物车: {product.name}（{skuCode}），本次新增 {quantity} 件，这款商品在购物车中共 {row.quantity} 件\n"
        f"单价 {money(product.price)}，这款商品小计 {money(product.price * row.quantity)}"
    )
    if product.stock < row.quantity:
        result += f"\n提示: 当前库存 {product.stock} 件，下单时会重新检查库存"
    return result
