"""订单：下单、支付、取消、改收货信息、查订单、查物流。"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, ToolError, tool
from ragent_agent.tools.mall import cart, coupons, text
from ragent_agent.tools.mall.store import CANCELLED, PAID, PENDING, SHIPPED, SIGNED, find_order, release
from ragent_agent.tools.mall.text import EMPTY, ON_SALE, money

_MAX_MONTHS = 24
# 固定列这么多笔，不让模型挑：挑小了会把多单汇总答成部分订单
_LIST_SIZE = 20
_PHONE = re.compile(r"[0-9+\-]{6,20}")
_MIN_ADDRESS_LENGTH = 6


def _check_receiver(phone: str | None, address: str | None, outcome: str) -> None:
    """打码的手机号、只到区级的地址不能写进订单。没给的不查，沿用原来的。"""
    if phone and not _PHONE.fullmatch(phone):
        raise ToolError(f"收货手机号格式不正确，{outcome}")
    if address and len(address) < _MIN_ADDRESS_LENGTH:
        raise ToolError(f"收货地址太短，需要省市区与详细门牌号，{outcome}")


class OrderItem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    skuCode: str = Field(title="商品型号", description="商品 SKU 型号，来自购物车查询")
    quantity: int = Field(title="数量", description="本次购买数量，必须为正整数")


@dataclass(frozen=True)
class _Receiver:
    name: str | None
    phone: str | None
    address: str | None

    @property
    def complete(self) -> bool:
        return bool(self.name and self.phone and self.address)


# ---------------------------------------------------------------- 下单
@tool(
    "create_order",
    "用当前登录用户购物车里的商品创建订单，下单后为待支付状态，不会自动支付，支付需另行调用支付工具。"
    "下单会占用库存并核销所选优惠券，最终单价、优惠与应付以本工具返回的为准。"
    "按 items 中的数量购买，购物车剩余数量保留",
    read_only=False,
)
async def create_order(
    ctx: ToolContext,
    items: Annotated[
        list[OrderItem],
        Field(title="商品与数量", min_length=1,
              description="要购买的商品列表，每项填写 skuCode 和 quantity。"
                          "数量是本次购买数量，可以少于购物车数量；买全部商品也要逐项列出型号与数量。"),
    ],
    couponCode: Annotated[
        str | None,
        Field(title="优惠券编码", description="要使用的优惠券编码，来自券包查询。能否使用最终由本工具判定，下单前可用券包查询试算"),
    ] = None,
    receiverName: Annotated[
        str | None,
        Field(title="收货人", description="收货人姓名，不传则沿用该用户最近一笔订单的收货信息（按下单时间取，不论订单状态）"),
    ] = None,
    receiverPhone: Annotated[
        str | None,
        Field(title="收货手机号", description="收货手机号，不传则沿用最近一笔订单的。查询返回的手机号是打码的，不要拿打码值回填"),
    ] = None,
    receiverAddress: Annotated[
        str | None,
        Field(title="收货地址", description="完整收货地址，要到门牌号，不传则沿用最近一笔订单的。"
                                            "查询返回的地址只到区级，不要拿它拼出「完整」地址"),
    ] = None,
) -> str:
    wanted: dict[str, int] = {}
    for item in items:
        if item.quantity <= 0:
            raise ToolError("购买数量必须大于 0，订单未创建")
        if item.skuCode in wanted:
            raise ToolError("同一商品型号不能重复填写，订单未创建")
        wanted[item.skuCode] = item.quantity
    _check_receiver(receiverPhone, receiverAddress, "订单未创建")
    given = _Receiver(receiverName, receiverPhone, receiverAddress)

    # 全在一个事务里，中途抛出去就整单回滚，已经扣的库存不会漏掉
    async with ctx.mall.transaction() as conn:
        # 锁住购物车的行，同一用户并发下单时后到的等在这里。不锁商品，否则所有人下单要排成一队
        lines = await (await conn.execute(
            f"{cart.LINES} AND c.sku_code = ANY(%s) ORDER BY c.create_time FOR UPDATE OF c",
            (ctx.user_id, list(wanted)),
        )).fetchall()  # fmt: skip
        _check(lines, wanted)
        total, by_category = Decimal(0), defaultdict(Decimal)
        for line in lines:
            subtotal = line.price * wanted[line.sku_code]
            total += subtotal
            by_category[line.category] += subtotal

        discount, coupon = Decimal(0), None
        if couponCode:
            coupon = await (await conn.execute(
                f"{coupons.HELD} AND uc.coupon_code = %s", (ctx.user_id, couponCode)
            )).fetchone()  # fmt: skip
            if coupon is None:
                raise ToolError(f"未找到优惠券 {couponCode}，先用券包查询确认编码")
            verdict = coupons.judge(coupon, total, by_category)
            if not verdict.usable:
                raise ToolError(f"{coupon.name}（{coupon.coupon_code}）{verdict.reason}，订单未创建")
            discount = verdict.discount
        receiver = await _receiver(conn, ctx.user_id, given)

        # 按编码顺序扣，两个人买同样几件时不会互相等成死锁
        for line in sorted(lines, key=lambda line: line.sku_code):
            deducted = await conn.execute(
                "UPDATE t_product_sku SET stock = stock - %(n)s, update_time = now()"
                " WHERE sku_code = %(sku)s AND status = %(on_sale)s AND stock >= %(n)s",
                {"n": wanted[line.sku_code], "sku": line.sku_code, "on_sale": ON_SALE},
            )
            if deducted.rowcount == 0:
                raise ToolError(f"{line.sku_name}（{line.sku_code}）的库存刚被买走，本单未创建，请重新查询库存后再试")

        order_no, payable = str(ctx.mall.next_id()), max(total - discount, Decimal(0))
        await conn.execute(
            "INSERT INTO t_order (id, order_no, user_id, status, total_amount, discount_amount, pay_amount, coupon_code,"
            " receiver_name, receiver_phone, receiver_address, create_time, update_time)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), now())",
            (ctx.mall.next_id(), order_no, ctx.user_id, PENDING, total, discount, payable, couponCode,
             receiver.name, receiver.phone, receiver.address),
        )  # fmt: skip
        for line in lines:
            count = wanted[line.sku_code]
            await conn.execute(
                "INSERT INTO t_order_item (id, order_no, sku_code, sku_name, price, quantity, create_time, update_time)"
                " VALUES (%s, %s, %s, %s, %s, %s, now(), now())",
                (ctx.mall.next_id(), order_no, line.sku_code, line.sku_name, line.price, count),
            )
            if count == line.quantity:
                await conn.execute(
                    "DELETE FROM t_cart WHERE user_id = %s AND sku_code = %s", (ctx.user_id, line.sku_code)
                )
            else:
                await conn.execute(
                    "UPDATE t_cart SET quantity = quantity - %s, update_time = now() WHERE user_id = %s AND sku_code = %s",
                    (count, ctx.user_id, line.sku_code),
                )
        if coupon:
            used = await conn.execute(
                "UPDATE t_user_coupon SET status = '已使用', order_no = %s, use_time = now(), update_time = now()"
                " WHERE user_id = %s AND coupon_code = %s AND status = '未使用'", (order_no, ctx.user_id, couponCode),
            )  # fmt: skip
            if used.rowcount == 0:
                raise ToolError(f"优惠券 {couponCode} 刚被另一笔订单用掉，本单未创建，可以不用券重新下单")

    receipt = ["订单已创建，当前为待支付", "", f"订单号: {order_no}", "", "商品明细:"]
    for line in lines:
        count = wanted[line.sku_code]
        receipt.append(f"- {line.sku_name}（{line.sku_code}）×{count}，单价 {money(line.price)}，小计 {money(line.price * count)}")
    receipt += ["", f"商品合计: {money(total)}"]
    if coupon:
        receipt.append(f"优惠券: {coupon.name}（{coupon.coupon_code}），抵扣 {money(discount)}")
    receipt += [
        f"应付金额: {money(payable)}", "",
        f"收货人: {receiver.name}",
        # 用户这次自己给的原样回显，沿用历史订单的照旧打码
        f"手机号: {receiver.phone if given.phone else text.mask_phone(receiver.phone)}",
        f"收货地址: {receiver.address if given.address else text.mask_address(receiver.address)}",
    ]  # fmt: skip
    if not given.complete:
        receipt.append("（未填写的收货信息沿用了最近一笔订单）")
    receipt += ["", (f"须在 {ctx.mall.order_timeout_minutes} 分钟内完成支付，超时订单会自动取消并退回库存与优惠券。"
                    "演示环境为模拟支付，不产生真实扣款")]
    return "\n".join(receipt)


def _check(lines: list[Any], wanted: dict[str, int]) -> None:
    if not lines:
        raise ToolError("购物车里没有这些商品: " + "、".join(wanted))
    if missing := [code for code in wanted if code not in {line.sku_code for line in lines}]:
        raise ToolError(f"购物车里没有 {'、'.join(missing)}，本单未创建。可以先加入购物车，或只买车里已有的商品")
    for line in lines:
        name, count = f"{line.sku_name}（{line.sku_code}）", wanted[line.sku_code]
        if line.quantity < count:
            raise ToolError(f"{name}购物车数量不足，要买 {count} 件但车里只有 {line.quantity} 件，本单未创建")
        if line.status != ON_SALE or line.stock <= 0:
            state = "已下架" if line.status != ON_SALE else "已经缺货"
            raise ToolError(f"{name}{state}，本单未创建。下单可以只选其余商品，不需要先从购物车移除")
        if line.stock < count:
            raise ToolError(
                f"{name}库存不足，要 {count} 件但只剩 {line.stock} 件，本单未创建。把数量调到 {line.stock} 件可以继续下单"
            )


async def _receiver(conn: Any, user_id: str, given: _Receiver) -> _Receiver:
    """没给的逐项沿用最近一笔有地址的订单。"""
    if given.complete:
        return given
    last = await (await conn.execute(
        "SELECT receiver_name, receiver_phone, receiver_address FROM t_order WHERE user_id = %s"
        " AND receiver_name IS NOT NULL AND receiver_address IS NOT NULL ORDER BY create_time DESC LIMIT 1", (user_id,),
    )).fetchone() or (None, None, None)  # fmt: skip
    merged = _Receiver(given.name or last[0], given.phone or last[1], given.address or last[2])
    if not merged.complete:
        raise ToolError("没有可用的收货信息，需要收货人、手机号和完整地址，订单未创建")
    return merged


# ---------------------------------------------------------------- 支付、取消、改地址
@tool(
    "pay_order",
    "为当前登录用户的待支付订单完成支付，支付后订单进入已支付待发货。这是演示环境的模拟支付，不接真实支付渠道、不产生真实扣款。"
    "待支付订单超时未付会被自动取消，此时支付会失败，需要重新下单",
    read_only=False,
)
async def pay_order(
    ctx: ToolContext,
    orderNo: Annotated[str, Field(title="订单号", description="要支付的订单号，取自下单返回或订单查询")],
) -> str:
    async with ctx.mall.transaction() as conn:
        paid = await (await conn.execute(
            "UPDATE t_order SET status = %s, pay_time = now(), update_time = now()"
            " WHERE order_no = %s AND user_id = %s AND status = %s RETURNING pay_amount",
            (PAID, orderNo, ctx.user_id, PENDING),
        )).fetchone()  # fmt: skip
        if paid is None:
            order = await _own_order(conn, orderNo, ctx.user_id)
            # 超时被取消和已经付过，用户的下一步完全不同，要说清是哪一种
            guide = {
                PAID: "这笔订单已经支付过了，不会重复扣款",
                CANCELLED: "订单已取消，可能是超时未支付被自动释放，库存已回补，用过的券已退回，需要的话可以重新下单",
            }.get(order.status, "订单已经不在待支付状态，无需再支付")
            raise ToolError(f"订单 {orderNo} 当前状态是{order.status}，未执行支付。{guide}")
    return "\n".join([
        f"订单 {orderNo} 支付成功", "", f"实付金额: {money(paid.pay_amount)}", f"当前状态: {PAID}", "",
        "这是演示环境的模拟支付，不产生真实扣款。仓库会尽快安排发货，发货后可用物流查询跟进",
    ])  # fmt: skip


@tool(
    "cancel_order",
    "取消当前登录用户的一笔订单，同时归还它占用的库存与优惠券。只有待支付和已支付待发货的订单能取消。订单号取自订单查询",
    read_only=False,
)
async def cancel_order(
    ctx: ToolContext,
    orderNo: Annotated[str, Field(title="订单号", description="要取消的订单号，来自订单查询，不要凭对话内容拼")],
) -> str:
    async with ctx.mall.transaction() as conn:
        order = await _own_order(conn, orderNo, ctx.user_id)
        if order.status not in (PENDING, PAID):
            guide = {
                SHIPPED: "包裹已经出库，订单不能再取消",
                SIGNED: "订单已签收，不能取消；售后是否受理按签收时间判定",
            }.get(order.status, "订单已经是取消状态，不需要再取消一次")
            raise ToolError(f"订单 {orderNo} 当前状态是{order.status}，未执行取消。{guide}")
        if not await release(conn, orderNo, order.status):
            raise ToolError(f"订单 {orderNo} 的状态刚发生变化，本次没有取消成功，请重新查询订单确认当前状态")
    lines = [f"订单 {orderNo} 已取消", "", "库存已回补到商品"]
    if order.coupon_code:
        lines.append(f"优惠券 {order.coupon_code} 已退回券包")
    if order.status == PAID:
        lines.append(f"实付 {money(order.pay_amount)} 将原路退回，演示环境为模拟退款，不产生真实资金变动")
    return "\n".join(lines)


@tool(
    "change_address",
    "修改当前登录用户某笔订单的收货信息，只有待支付和已支付待发货的订单能改，已发货之后改不动。"
    "收货人、手机号、地址只传要修改的项，传了就会覆盖原值",
    read_only=False,
)
async def change_address(
    ctx: ToolContext,
    orderNo: Annotated[str, Field(title="订单号", description="要修改的订单号，来自订单查询，不要凭对话内容拼")],
    receiverName: Annotated[
        str | None, Field(title="收货人", description="新的收货人姓名，不改则不要传")
    ] = None,
    receiverPhone: Annotated[
        str | None,
        Field(title="收货手机号", description="新的收货手机号，不改则不要传。查询返回的手机号是打码的，不要拿打码值回填"),
    ] = None,
    receiverAddress: Annotated[
        str | None,
        Field(title="收货地址", description="新的完整收货地址，要到门牌号，不改则不要传。"
                                            "查询返回的地址只到区级，不要拿它拼出「完整」地址"),
    ] = None,
) -> str:
    if not (receiverName or receiverPhone or receiverAddress):
        raise ToolError("没有要修改的内容，收货人、手机号、地址至少提供一项")
    _check_receiver(receiverPhone, receiverAddress, "收货信息未修改")
    async with ctx.mall.transaction() as conn:
        order = await _own_order(conn, orderNo, ctx.user_id)
        if order.status not in (PENDING, PAID):
            guide = {
                SHIPPED: "包裹已经出库，订单里的收货信息不能再修改", SIGNED: "订单已签收，收货信息不再可改",
            }.get(order.status, "订单已取消，收货信息不再可改")  # fmt: skip
            raise ToolError(f"订单 {orderNo} 当前状态是{order.status}，收货信息未修改。{guide}")
        # 没传的一个都不动，别让“只改手机号”把地址清空
        updated = await conn.execute(
            "UPDATE t_order SET receiver_name = COALESCE(%s, receiver_name), receiver_phone = COALESCE(%s, receiver_phone),"
            " receiver_address = COALESCE(%s, receiver_address), update_time = now()"
            " WHERE order_no = %s AND status = ANY(%s)",
            (receiverName, receiverPhone, receiverAddress, orderNo, [PENDING, PAID]),
        )
        if updated.rowcount == 0:
            raise ToolError(f"订单 {orderNo} 的状态刚发生变化，收货信息没有改动，请重新查询订单确认当前状态")
    changed = {"收货人": receiverName, "手机号": receiverPhone, "地址": receiverAddress}
    return "\n".join([
        f"订单 {orderNo} 的收货信息已更新（当前状态：{order.status}）", "",
        *(f"{name}: {value}" for name, value in changed.items() if value), "", "其余收货信息未变动",
    ])  # fmt: skip


async def _own_order(conn: Any, order_no: str, user_id: str) -> Any:
    order = await find_order(conn, order_no, user_id)
    if order is None:
        raise ToolError(f"未找到订单 {order_no}")
    return order


# ---------------------------------------------------------------- 查询
@tool(
    "query_order",
    "查询当前登录用户的订单，只能查本账号名下的，不能按手机号、姓名或其他账号查。"
    "传订单号返回单笔详情，含状态、下单支付发货签收四个时间、商品明细、金额与是否用券、运单号、收货信息，"
    "已签收的还会给出原订单售后窗口的截止日期与剩余天数，同一商品行换过货的会注明换回新品的期限需人工核实；"
    "不传订单号返回近几个月的订单列表，按下单时间倒序最多列 20 笔，并给出这段时间的订单总数。运单号只能从这里取得",
    read_only=True,
)
async def query_order(
    ctx: ToolContext,
    orderNo: Annotated[str | None, Field(description="订单号，取自订单列表；不填则返回订单列表")] = None,
    months: Annotated[int, Field(description="不填订单号时查近几个月的订单，默认 3，最多 24")] = 3,
) -> str:
    if orderNo is None:
        return await _recent(ctx, min(months, _MAX_MONTHS) if months > 0 else 3)
    async with ctx.mall.transaction() as conn:
        order = await find_order(conn, orderNo, ctx.user_id)
        if order is None:
            return f"未找到订单 {orderNo}"
        items = await _items(conn, [orderNo])
        exchanged = await (await conn.execute(
            "SELECT after_sale_no, sku_code FROM t_after_sale WHERE order_no = %s AND type = '换货' AND status = '已完成'"
            " ORDER BY create_time DESC", (orderNo,),
        )).fetchall()  # fmt: skip
    lines = [f"【订单 {orderNo}】{order.status}", "", f"下单时间: {text.date_time(order.create_time)}"]
    for label, value in (("支付", order.pay_time), ("发货", order.ship_time), ("签收", order.receive_time),
                         ("取消", order.cancel_time)):  # fmt: skip
        if value:
            lines.append(f"{label}时间: {text.date_time(value)}")
    lines += ["", "商品:"]
    lines += [f"{n}. {i.sku_name}（{i.sku_code}）| 单价 {money(i.price)} | ×{i.quantity}" for n, i in enumerate(items, 1)]
    lines += ["", f"商品总额: {money(order.total_amount)}"]
    if order.discount_amount > 0:
        coupon = f"（券 {order.coupon_code}）" if order.coupon_code else ""
        lines.append(f"优惠: -{money(order.discount_amount)}{coupon}")
    if not order.coupon_code:
        # 没用券也要明说，不然模型会照手册的通用话术告诉用户“券会退回”
        lines.append("优惠券: 本单未使用")
    lines += [
        f"{_amount_label(order)}: {money(order.pay_amount)}", "",
        f"收货信息: {order.receiver_name} | {text.mask_phone(order.receiver_phone)} | {text.mask_address(order.receiver_address)}",
        f"运单号: {order.tracking_no or '尚未发货'}",
    ]  # fmt: skip
    if order.receive_time:
        lines += ["", text.return_window(order.receive_time, clock.today())]
        if exchanged:
            sales = "、".join(f"{row.after_sale_no}（{row.sku_code}）" for row in exchanged)
            lines.append(f"该商品行已有已完成的换货单 {sales}，上面的窗口按原订单签收时间计算；"
                         "换回新品的 7 天、15 天退换期限需人工核实，同单其他商品不受影响")
    return "\n".join(lines)


async def _recent(ctx: ToolContext, months: int) -> str:
    since = datetime.combine(clock.add_months(clock.today(), -months), time(), clock.ZONE)
    async with ctx.mall.transaction() as conn:
        orders = await (await conn.execute(
            "SELECT *, COUNT(*) OVER () AS total FROM t_order WHERE user_id = %s AND create_time >= %s"
            " ORDER BY create_time DESC LIMIT %s", (ctx.user_id, since, _LIST_SIZE),
        )).fetchall()  # fmt: skip
        items = await _items(conn, [o.order_no for o in orders])
    if not orders:
        more = f"；更早的购买可把 months 调大（最多 {_MAX_MONTHS}）再查" if months < _MAX_MONTHS else ""
        return f"近 {months} 个月没有订单{more}"
    # 总数和列出的笔数一起报，不然模型分不出这是全部还是一部分
    total, listed = orders[0].total, len(orders)
    lines = [
        f"【近 {months} 个月共 {total} 笔订单，已全部列出】" if listed >= total
        else f"【近 {months} 个月共 {total} 笔订单，以下为最近 {listed} 笔，其余 {total - listed} 笔未列出】", "",
    ]  # fmt: skip
    for number, order in enumerate(orders, 1):
        goods = "、".join(f"{i.sku_name} ×{i.quantity}" for i in items if i.order_no == order.order_no)
        lines += [
            (f"{number}. 订单 {order.order_no} | {order.status} | {_amount_label(order)} {money(order.pay_amount)}"
             f" | 下单 {text.date_time(order.create_time)}"),
            f"   商品: {goods or EMPTY}",
        ]
        if order.tracking_no:
            lines.append(f"   运单号: {order.tracking_no}")
    return "\n".join(lines)


async def _items(conn: Any, order_nos: list[str]) -> list[Any]:
    return await (await conn.execute(
        "SELECT * FROM t_order_item WHERE order_no = ANY(%s) ORDER BY order_no, id", (order_nos,)
    )).fetchall()  # fmt: skip


def _amount_label(order: Any) -> str:
    """下单时就有金额了，没付钱的不能说成“实付”。"""
    return "实付" if order.pay_time else "应付"


@tool(
    "query_logistics",
    "按运单号查询物流轨迹，返回对应订单号、订单状态与全部轨迹节点，由新到旧。运单号取自订单查询",
    read_only=True,
)
async def query_logistics(
    ctx: ToolContext, trackingNo: Annotated[str, Field(description="运单号，从订单查询的结果里取")]
) -> str:
    async with ctx.mall.transaction() as conn:
        # 归属看订单。运单号猜得出来，不能只凭它就给轨迹
        order = await (await conn.execute(
            "SELECT * FROM t_order WHERE tracking_no = %s AND user_id = %s", (trackingNo, ctx.user_id)
        )).fetchone()  # fmt: skip
        if order is None:
            return f"未找到运单 {trackingNo} 的物流信息"
        traces = await (await conn.execute(
            "SELECT * FROM t_logistics_trace WHERE tracking_no = %s ORDER BY trace_time DESC", (trackingNo,)
        )).fetchall()  # fmt: skip
    lines = [f"【运单 {trackingNo}】对应订单 {order.order_no}，订单状态 {order.status}",
             f"发货时间: {text.date_time(order.ship_time)}"]
    if order.receive_time:
        lines.append(f"签收时间: {text.date_time(order.receive_time)}")
    if not traces:
        return "\n".join([*lines, "", "暂无轨迹节点，包裹可能刚揽收"])
    latest = traces[0]
    lines += ["", f"最新: {text.date_time(latest.trace_time)} {latest.location} {latest.description}",
              "", f"全部轨迹（共 {len(traces)} 条，由新到旧）:"]
    lines += [f"{n}. {text.date_time(t.trace_time)} | {t.location} | {t.description}" for n, t in enumerate(traces, 1)]
    return "\n".join(lines)
