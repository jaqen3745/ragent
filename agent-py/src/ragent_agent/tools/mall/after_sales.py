"""售后申请、售后进度、转人工工单。"""

from typing import Annotated, Any, Literal

from psycopg.errors import UniqueViolation
from pydantic import Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, ToolError, tool
from ragent_agent.tools.mall import text
from ragent_agent.tools.mall.store import PAID, PENDING, SIGNED, find_order
from ragent_agent.tools.mall.text import EMPTY, QUALITY_DAYS, RETURN_DAYS

# 过了七天只受理质量问题。“仅退款”不在其中，那一档的典型情况是货没收到，该转人工
_QUALITY_TYPES = ("退货退款", "换货")
_MAX_REASON = 256
_MAX_TICKET = 500
_MAX_ROWS = 20
# 状态的意思随结果一起给。只给“处理中”三个字，模型会读成仍在审核，或者断言退款还没发起
_LEGEND = (
    "状态说明：待处理 = 等待人工审核；处理中 = 审核已通过，寄回、验收或检测、退款发起都在这一状态内，系统不区分；"
    "已完成 = 处理结束"
)


@tool(
    "apply_after_sale",
    "为当前登录用户某笔订单中的一个商品行发起售后申请，提交后进入人工审核，结果以审核为准。"
    "只受理已签收的订单，受理档位由本工具按签收时间判定：签收后七个自然日内受理退货退款、换货和仅退款；"
    "第 8 到 15 天为质量问题档，只受理退货退款和换货；超过 15 天不受理。"
    "本工具只校验订单状态、受理档位、商品归属和重复申请，不判断申请是否符合退换政策、是否属于质量问题。"
    "订单号与商品型号取自订单查询",
    read_only=False,
)
async def apply_after_sale(
    ctx: ToolContext,
    orderNo: Annotated[str, Field(title="订单号", description="要申请售后的订单号，来自订单查询")],
    skuCode: Annotated[
        str,
        Field(title="商品型号", description="要申请售后的商品 SKU 型号，取自该订单的商品明细。"
                                            "售后作用于这一商品行的全部数量，不支持只退其中几件"),
    ],
    type: Annotated[
        Literal["退货退款", "换货", "仅退款"],
        Field(title="售后类型", description="售后类型：退货退款需寄回商品；换货只换同款同配置；仅退款不寄回商品。"
                                            "签收超过七天只受理退货退款和换货"),
    ],
    reason: Annotated[str, Field(title="申请原因", description="申请原因，即用户说明的问题")],
) -> str:
    reason = reason[:_MAX_REASON]
    async with ctx.mall.transaction() as conn:
        order = await find_order(conn, orderNo, ctx.user_id)
        if order is None:
            raise ToolError(f"未找到订单 {orderNo}")
        window = _window(order, type)
        items = await (await conn.execute(
            "SELECT sku_code, sku_name FROM t_order_item WHERE order_no = %s ORDER BY id", (orderNo,)
        )).fetchall()  # fmt: skip
        item = next((i for i in items if i.sku_code.lower() == skuCode.lower()), None)
        if item is None:
            goods = "、".join(f"{i.sku_name}（{i.sku_code}）" for i in items) or EMPTY
            raise ToolError(f"订单 {orderNo} 里没有 {skuCode}，该订单包含: {goods}")
        await _reject_duplicate(conn, orderNo, item)
        [existing] = await (await conn.execute(
            "SELECT count(*) FROM t_after_sale WHERE order_no = %s", (orderNo,)
        )).fetchone()  # fmt: skip
        number = f"AS{orderNo}{existing + 1:03d}"
        try:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO t_after_sale (id, after_sale_no, order_no, sku_code, type, reason, status, create_time,"
                    " update_time) VALUES (%s, %s, %s, %s, %s, %s, '待处理', now(), now())",
                    (ctx.mall.next_id(), number, orderNo, item.sku_code, type, reason),
                )
        except UniqueViolation as e:
            # 查过之后、写进去之前又来了一张
            await _reject_duplicate(conn, orderNo, item)
            raise ToolError("售后申请提交失败，请稍后重试") from e
    return "\n".join([
        "售后申请已提交，等待人工审核", "", f"售后单号: {number}", f"订单号: {orderNo}",
        f"商品: {item.sku_name}（{item.sku_code}）", f"类型: {type}", f"受理档位: {window}", f"原因: {reason}",
        "状态: 待处理", "", "审核结果与后续处理以人工审核为准，进度可用售后进度查询跟进",
    ])  # fmt: skip


def _window(order: Any, kind: str) -> str:
    """属于哪一档，按签收时间现算。能不能退由审核和检测决定，这里只管时间和类型。"""
    if order.status != SIGNED:
        hint = "，该状态下可以取消订单" if order.status in (PENDING, PAID) else ""
        raise ToolError(
            f"订单 {order.order_no} 当前状态是{order.status}，未提交售后申请。售后只受理已签收的订单{hint}"
        )
    if order.receive_time is None:
        raise ToolError(f"订单 {order.order_no} 没有签收时间，无法判定受理档位，未提交售后申请")
    today, days = clock.today(), (clock.today() - text.day_of(order.receive_time)).days
    no_reason, quality = text.deadline(order.receive_time, RETURN_DAYS), text.deadline(order.receive_time, QUALITY_DAYS)
    if today > quality:
        raise ToolError(f"订单 {order.order_no} 已签收 {days} 天，七天无理由已于 {no_reason} 截止、"
                        f"十五天质量问题已于 {quality} 截止，未提交售后申请")
    if today <= no_reason:
        return f"签收七天内（{no_reason} 24:00 截止）"
    if kind not in _QUALITY_TYPES:
        raise ToolError(f"订单 {order.order_no} 已签收 {days} 天，处于质量问题档（{quality} 24:00 截止），"
                        f"只受理{'、'.join(_QUALITY_TYPES)}，未提交售后申请")
    return f"签收第 8 到 15 天，质量问题档（{quality} 24:00 截止）"


async def _reject_duplicate(conn: Any, order_no: str, item: Any) -> None:
    """重复提交时回原来的单号，比假装成功有用。"""
    opened = await (await conn.execute(
        "SELECT after_sale_no, type, status FROM t_after_sale WHERE order_no = %s AND sku_code = %s"
        " AND status IN ('待处理', '处理中') LIMIT 1", (order_no, item.sku_code),
    )).fetchone()  # fmt: skip
    if opened:
        raise ToolError(
            f"订单 {order_no} 的 {item.sku_name} 已经有一张未结束的售后单 {opened.after_sale_no}"
            f"（{opened.type}·{opened.status}），未重复提交。可以用售后进度查询看处理到哪一步了"
        )


@tool(
    "query_after_sale",
    "查询当前登录用户的售后单进度，返回售后单号、对应订单与商品、售后类型、原因、当前状态与申请、更新、完成时间；"
    "不返回仓库验收、检测、退款发起等细分节点。两个参数都不填则列出名下最近 20 张售后单",
    read_only=True,
)
async def query_after_sale(
    ctx: ToolContext,
    afterSaleNo: Annotated[str | None, Field(description="售后单号，取自售后查询或售后申请的结果")] = None,
    orderNo: Annotated[str | None, Field(description="订单号，查这一单下的全部售后单")] = None,
) -> str:
    where, params = "", [ctx.user_id]
    for column, value in (("after_sale_no", afterSaleNo), ("order_no", orderNo)):
        if value:
            where += f" AND a.{column} = %s"
            params.append(value)
    async with ctx.mall.transaction() as conn:
        rows = await (await conn.execute(
            "SELECT a.*, i.sku_name FROM t_after_sale a JOIN t_order o ON o.order_no = a.order_no"
            " LEFT JOIN t_order_item i ON i.order_no = a.order_no AND i.sku_code = a.sku_code"
            f" WHERE o.user_id = %s{where} ORDER BY a.create_time DESC LIMIT {_MAX_ROWS}", params,
        )).fetchall()  # fmt: skip
    if not rows:
        if afterSaleNo:
            return f"未找到售后单 {afterSaleNo}"
        return f"未找到订单 {orderNo} 的售后单" if orderNo else "当前账号名下还没有售后单"
    lines = [f"【售后单 {len(rows)} 张】", _LEGEND]
    for row in rows:
        lines += [
            "", f"售后单号: {row.after_sale_no}", f"对应订单: {row.order_no}",
            f"商品: {row.sku_name or EMPTY}（{row.sku_code}）", f"类型: {row.type} | 当前状态: {row.status}",
            f"原因: {row.reason or EMPTY}", f"申请时间: {text.date_time(row.create_time)}",
            f"最近更新: {text.date_time(row.update_time)}",
        ]  # fmt: skip
        if row.finish_time:
            lines.append(f"完成时间: {text.date_time(row.finish_time)}")
    return "\n".join(lines)


@tool(
    "submit_ticket",
    "为当前登录用户提交人工客服工单，提交后由人工跟进。分类和描述都一样、还没受理的工单不会重复建。工单提交后不能修改、也没有查询工单进度的工具，人工能否办成以人工处理结果为准",
    read_only=False,
)
async def submit_ticket(
    ctx: ToolContext,
    category: Annotated[
        Literal["订单问题", "商品问题", "售后问题", "投诉建议", "其他"], Field(title="问题分类", description="问题分类")
    ],
    content: Annotated[
        str,
        Field(title="问题描述", description="问题描述，只写用户说过的和工具查到的：订单号、商品型号、故障现象、"
              "用户原话里的诉求。用户提过的排查照原话记录，没提就不写，不要补「无」「未尝试」。"
              "用户还没选定的事（寄修还是到店、什么时间）写「待与用户确认」，"
              "不替用户选；用户没答应的事不写；收货人、电话、地址不写，人工凭订单号能查到"),
    ],
) -> str:
    content, prefix = content[:_MAX_TICKET], f"TK{clock.today():%Y%m%d}"
    async with ctx.mall.transaction() as conn:
        # 单号按天累计，排队取号，同时提交也不会重
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('mall_ticket_no'))")
        # 上一次的结果没收到、又确认了一遍时，不能让人工看到两张一样的
        existing = await (await conn.execute(
            "SELECT ticket_no FROM t_ticket WHERE user_id = %s AND category = %s AND content = %s AND status = '待受理'"
            " LIMIT 1", (ctx.user_id, category, content),
        )).fetchone()  # fmt: skip
        if existing:
            return f"同样内容的工单之前已经提交，还在待受理，这次没有重复提交\n\n工单号: {existing.ticket_no}"
        [today] = await (await conn.execute(
            "SELECT count(*) FROM t_ticket WHERE ticket_no LIKE %s", (f"{prefix}%",)
        )).fetchone()  # fmt: skip
        number = f"{prefix}{today + 1:04d}"
        await conn.execute(
            "INSERT INTO t_ticket (id, ticket_no, user_id, category, content, status, create_time, update_time)"
            " VALUES (%s, %s, %s, %s, %s, '待受理', now(), now())",
            (ctx.mall.next_id(), number, ctx.user_id, category, content),
        )
    return "\n".join([
        "已提交人工客服工单", "", f"工单号: {number}", f"分类: {category}", "状态: 待受理", f"描述: {content}", "",
        "工单将由人工客服跟进。工单提交后不能修改，也查不了进度",
    ])  # fmt: skip
