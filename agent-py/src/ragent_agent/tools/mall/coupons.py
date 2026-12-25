"""优惠券。查询时的试算和下单时的实扣用同一份规则，否则迟早变成“查的时候说能用，下单说不能用”。"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from pydantic import Field

from ragent_agent.tools import clock
from ragent_agent.tools.base import ToolContext, ToolError, tool
from ragent_agent.tools.mall import text
from ragent_agent.tools.mall.text import money

UNUSED, USED, EXPIRED, ALL = "未使用", "已使用", "已过期", "全部"
HELD = (
    "SELECT uc.status AS held_status, uc.order_no, uc.use_time, c.coupon_code, c.name, c.type, c.threshold,"
    " c.discount_value, c.category, c.valid_from, c.valid_to"
    " FROM t_user_coupon uc JOIN t_coupon c ON c.coupon_code = uc.coupon_code WHERE uc.user_id = %s"
)


@dataclass(frozen=True)
class Verdict:
    usable: bool
    discount: Decimal
    reason: str


def status_of(coupon: Any) -> str:
    """库里只记有没有用掉，过没过期按当前时间现判。"""
    if coupon.held_status == USED:
        return USED
    return EXPIRED if coupon.valid_to < clock.now() else UNUSED


def judge(coupon: Any, amount: Decimal, by_category: Mapping[str, Decimal | None]) -> Verdict:
    """品类券按品类小计判门槛，拿不到小计才按合计判，并在文案里说明。"""

    def no(reason: str) -> Verdict:
        return Verdict(False, Decimal(0), f"不可用，{reason}")

    if (status := status_of(coupon)) != UNUSED:
        return no(f"该券{status}")
    if coupon.valid_from > clock.now():
        return no(f"该券 {text.day_of(coupon.valid_from)} 起生效")
    base, scope = amount, "合计金额"
    if coupon.category:
        if by_category and coupon.category not in by_category:
            return no(f"本单没有{coupon.category}类商品")
        subtotal = by_category.get(coupon.category)
        if subtotal is None:
            scope = f"合计金额（未提供{coupon.category}小计，结果仅供参考）"
        else:
            base, scope = subtotal, f"{coupon.category}小计"
    if base < coupon.threshold:
        gap = money(coupon.threshold - base)
        return no(f"{scope} {money(base)} 未达门槛 {money(coupon.threshold)}，还差 {gap}")
    if coupon.type == "折扣":
        # 只折适用的那部分
        discount = (base * (1 - coupon.discount_value)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    else:
        discount = min(coupon.discount_value, amount)
    return Verdict(True, discount, f"可用，按{scope}判定，可抵扣 {money(discount)}")


def _rule(coupon: Any) -> str:
    threshold = f"满 {money(coupon.threshold)}" if coupon.threshold > 0 else "无门槛"
    if coupon.type != "折扣":
        return f"{threshold}，减 {money(coupon.discount_value)}"
    # 0.90 写成“9 折”，模型照抄才不会说成“零点九折”
    tenth = (coupon.discount_value * 10).quantize(Decimal("0.1"), ROUND_HALF_UP).normalize()
    return f"{threshold}，按 {tenth:f} 折"


@tool(
    "query_coupons",
    "查询当前登录用户的优惠券，返回名称、券码、类型、门槛、适用品类与有效期。"
    "传入结算金额和品类小计后，会逐张判定能否使用并算出抵扣金额，给出最优的一张。"
    "试算结果仅供参考，下单时以创建订单返回的实际抵扣为准",
    read_only=True,
)
async def query_coupons(
    ctx: ToolContext,
    amount: Annotated[
        float | None,
        Field(description="本次要买的商品合计金额，填了才会逐张试算能不能用、能抵多少；只买购物车里的部分商品时按这几件计算"),
    ] = None,
    categoryAmounts: Annotated[
        str | None,
        Field(description="本次要买的商品的品类小计，形如 手机:3999,耳机:1200。买整车时照抄购物车查询的「品类小计」一行，"
              "只买其中几件时按这几件的单价乘数量计算；试算品类券必须传准确的品类小计"),
    ] = None,
    status: Annotated[
        Literal["未使用", "已使用", "已过期", "全部"], Field(description="持券状态，默认只看未使用的")
    ] = "未使用",
) -> str:
    async with ctx.mall.transaction() as conn:
        held = await (await conn.execute(f"{HELD} ORDER BY c.valid_to", (ctx.user_id,))).fetchall()
    coupons = [c for c in held if status in (ALL, status_of(c))]
    if not coupons:
        return "当前账号名下没有优惠券" if status == ALL else f"当前账号名下没有{status}的优惠券"
    total, by_category = text.decimal(amount), _parse_amounts(categoryAmounts)
    lines, best = [f"【优惠券 {len(coupons)} 张·{status}】"], None
    for coupon in coupons:
        lines += [
            "", f"{coupon.name}（{coupon.coupon_code}）",
            f"   类型: {coupon.type} | {_rule(coupon)}",
            f"   适用品类: {coupon.category or '全品类'}",
            f"   有效期: {text.day_of(coupon.valid_from)} 至 {text.day_of(coupon.valid_to)}",
            f"   状态: {status_of(coupon)}",
        ]  # fmt: skip
        if coupon.order_no:
            lines.append(f"   已用于订单: {coupon.order_no}（{text.date_time(coupon.use_time)}）")
        if total is not None and status_of(coupon) == UNUSED:
            verdict = judge(coupon, total, by_category)
            lines.append(f"   本单试算: {verdict.reason}")
            if verdict.usable and verdict.discount > (best[1] if best else 0):
                best = coupon, verdict.discount
    if total is not None:
        lines += ["", f"结算金额: {money(total)}"]
        lines.append(
            f"最优选择: {best[0].name}（{best[0].coupon_code}），可抵扣 {money(best[1])}，实付 {money(total - best[1])}"
            if best else "本单暂时没有可用的券"
        )  # fmt: skip
    return "\n".join(lines)


def _parse_amounts(raw: str | None) -> dict[str, Decimal | None]:
    """认“手机:3999”，也认光写“手机”，后者金额留空。"""
    amounts: dict[str, Decimal | None] = {}
    # 冒号两边的空格、金额里的千分位要先去掉，不然下面当分隔符切开，小计就丢了，不够门槛的券会判成可用
    cleaned = re.sub(r"\s*[:：]\s*", ":", raw or "")
    cleaned = re.sub(r"(?<=\d),(?=\d{3}(?:[.元,，、\s]|$))", "", cleaned)
    for part in text.split(cleaned):
        category, _, value = part.partition(":")
        if not category:
            continue
        amount = text.decimal(value.strip("¥￥元")) if value else amounts.get(category)
        if (value and amount is None) or (not value and text.decimal(category) is not None):
            raise ToolError(f"认不出“{part}”里的品类小计，按 手机:3999,耳机:1200 的写法填")
        amounts[category] = amount
    return amounts


