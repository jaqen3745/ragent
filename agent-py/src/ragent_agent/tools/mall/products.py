"""商品查询。商品对谁都一样，不按用户过滤。"""

from typing import Annotated, Any, Literal

from pydantic import Field

from ragent_agent.tools.base import ToolContext, tool
from ragent_agent.tools.mall import text
from ragent_agent.tools.mall.text import EMPTY, ON_SALE, money

_MAX_SPUS = 20
# 一款最多有六十几个容量颜色组合
_MAX_SKUS = 40


@tool(
    "search_product",
    "检索比特严选在售商品，支持按品类、价格区间、标签、关键词筛选。按条件筛选时按商品款返回，一款一条，给出价格区间与可选配置数；"
    "要具体到某个容量某个颜色时，用 spuCodes 取该款的全部配置及其下单编码",
    read_only=True,
)
async def search_product(
    ctx: ToolContext,
    spuCodes: Annotated[
        str | None,
        Field(description="按商品款查，多个用逗号分隔，款编码取自之前的商品查询结果；返回该款全部可选配置与各自的下单编码"),
    ] = None,
    skuCodes: Annotated[
        str | None,
        Field(description="按下单编码精确查，多个用逗号分隔，编码取自订单、购物车或之前的商品查询结果；"
              "不要同时传 spuCodes（同时传时按款查），其余筛选条件不生效，已下架的也一起返回"),
    ] = None,
    category: Annotated[
        Literal["手机", "平板", "电脑", "智能手表", "耳机音频", "智能家居", "空间计算", "配件"] | None,
        Field(description="一级品类"),
    ] = None,
    keyword: Annotated[str | None, Field(description="关键词，在商品名、子品类、标签和卖点里模糊匹配")] = None,
    tags: Annotated[
        str | None, Field(description="标签，多个用逗号分隔，需全部命中，如 长续航,大字体")
    ] = None,
    minPrice: Annotated[float | None, Field(description="价格下限，单位元")] = None,
    maxPrice: Annotated[float | None, Field(description="价格上限，单位元")] = None,
    sort: Annotated[
        Literal["price_asc", "price_desc"], Field(description="排序：price_asc 价格升序、price_desc 价格降序")
    ] = "price_asc",
    limit: Annotated[int, Field(description="返回条数，默认 10，最多 20")] = 10,
) -> str:
    spus, skus, wanted = text.split(spuCodes), text.split(skuCodes), text.split(tags)
    order = "DESC" if sort == "price_desc" else "ASC"
    if spus or skus:
        column, codes = ("spu_code", spus) if spus else ("sku_code", skus)
        async with ctx.mall.transaction() as conn:
            rows = await (await conn.execute(
                "SELECT s.sku_code, p.name AS spu_name, p.category, p.sub_category, s.specs, p.specs AS spu_specs,"
                "  s.price, s.stock, s.status"
                " FROM t_product_sku s JOIN t_product p ON p.spu_code = s.spu_code"
                f" WHERE s.{column} = ANY(%s) ORDER BY s.spu_code, s.price {order}, s.sku_code LIMIT %s",
                (codes, _MAX_SKUS + 1),
            )).fetchall()  # fmt: skip
        label = "按款查配置" if spus else "按下单编码精确查"
        return _render_skus(rows, f"{label}: {'、'.join(codes)}")

    low, high = text.decimal(minPrice), text.decimal(maxPrice)
    prices, where, params = "", "", []
    for operator, bound in ((">=", low), ("<=", high)):
        if bound is not None:
            prices += f" AND price {operator} %s"
            params.append(bound)
    if category:
        where += " AND p.category = %s"
        params.append(category)
    if keyword:
        fields = ("p.name", "p.sub_category", "p.brand", "p.tags", "p.selling_point")
        where += f" AND ({' OR '.join(f'{f} ILIKE %s' for f in fields)})"
        params += [f"%{keyword}%"] * len(fields)
    for tag in wanted:
        where += " AND p.tags ILIKE %s"
        params.append(f"%{tag}%")
    async with ctx.mall.transaction() as conn:
        # 价格条件作用在单个配置上，回显的区间才一定落在用户要的范围内。
        # 配件排在设备后面：配件名里都带着适配机型，不分层的话问“iPhone 17”会先返回十个保护壳
        rows = await (await conn.execute(
            "SELECT p.spu_code, p.name, p.category, p.sub_category, p.brand, p.brand_owner, p.specs, p.tags,"
            "  p.selling_point, a.sku_count, a.stock, a.min_price, a.max_price, COUNT(*) OVER () AS total"
            " FROM t_product p JOIN (SELECT spu_code, COUNT(*) AS sku_count, SUM(stock) AS stock,"
            f"   MIN(price) AS min_price, MAX(price) AS max_price FROM t_product_sku WHERE status = '{ON_SALE}'{prices}"
            "   GROUP BY spu_code) a ON a.spu_code = p.spu_code"
            f" WHERE p.status = '{ON_SALE}'{where}"
            f" ORDER BY CASE WHEN p.category = '配件' THEN 1 ELSE 0 END, a.min_price {order}, p.spu_code LIMIT %s",
            (*params, min(limit, _MAX_SPUS) if limit > 0 else 10),
        )).fetchall()  # fmt: skip
    # 回显实际生效的条件，模型才知道这批结果是按什么筛的
    used = ["仅在售"]
    if category:
        used.append(f"品类 {category}")
    if keyword:
        used.append(f"关键词 {keyword}")
    if wanted:
        used.append(f"标签 {'+'.join(wanted)}")
    if low is not None or high is not None:
        used.append(f"价格 {'不限' if low is None else money(low)} ~ {'不限' if high is None else money(high)}")
    used.append("价格降序" if order == "DESC" else "价格升序")
    return _render_spus(rows, "，".join(used))


def _render_spus(spus: list[Any], criteria: str) -> str:
    if not spus:
        return "没有符合条件的商品，可以放宽价格区间或换个品类再试"
    listed, total = len(spus), spus[0].total
    # 只报列出的条数，模型会把截断后的结果当成全部
    head = f"【命中 {listed} 款】" if listed >= total else f"【共 {total} 款，列出前 {listed} 款】"
    lines = [f"{head}{criteria}"]
    for number, p in enumerate(spus, 1):
        price = money(p.min_price)
        if p.min_price != p.max_price:
            price += f" 起，最高 {money(p.max_price)}"
        lines += [
            "", f"{number}. {p.name}（{p.spu_code}）",
            f"   品类: {p.category} / {p.sub_category or EMPTY} | 品牌: {p.brand}（{p.brand_owner}）",
            f"   价格: {price} | {text.stock_label(ON_SALE, p.stock)}",
            f"   可选配置: {p.sku_count} 种，要具体到容量颜色请用 spuCodes={p.spu_code} 再查一次",
            f"   规格: {text.specs(p.specs)}",
            f"   标签: {p.tags or EMPTY}",
            f"   卖点: {p.selling_point or EMPTY}",
        ]  # fmt: skip
    if total > listed:
        lines += ["", (f"（其余 {total - listed} 款未列出：设备排在配件前，同类按上面的价格顺序；"
                       "可加品类、价格区间或换更具体的关键词再查）")]
    return "\n".join(lines)


def _render_skus(skus: list[Any], criteria: str) -> str:
    if not skus:
        return "没有找到对应的商品配置，请确认款编码或下单编码是否正确"
    shown = skus[:_MAX_SKUS]
    lines, current = [f"【{len(shown)} 个配置】{criteria}"], None
    for sku in shown:
        if sku.spu_name != current:
            current = sku.spu_name
            lines += ["", f"■ {current}（{sku.category} / {sku.sub_category or EMPTY}）",
                      f"   款级规格: {text.specs(sku.spu_specs)}"]
        lines.append(f"   {text.specs(sku.specs)} | {money(sku.price)} | {text.stock_label(sku.status, sku.stock)}"
                     f" | 下单编码 {sku.sku_code}")
    if len(skus) > _MAX_SKUS:
        lines += ["", f"（配置较多，只列出前 {_MAX_SKUS} 个，可缩小到单个款再查）"]
    return "\n".join(lines)
