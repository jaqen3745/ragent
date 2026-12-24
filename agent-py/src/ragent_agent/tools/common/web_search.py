"""You.com 联网搜索。设了环境变量 YDC_API_KEY 才会出现在工具清单里。"""

import os
from typing import Annotated, Any, Literal

from pydantic import Field

from ragent_agent.tools.base import ToolContext, ToolError, tool

API_URL = "https://ydc-index.io/v1/search"
_KEY = "YDC_API_KEY"
_TIMEOUT_SECONDS = 10


@tool(
    "youcom_search",
    "基于 You.com Search API 的联网搜索，返回带来源链接和摘录片段的网页与新闻结果。需要配置 YDC_API_KEY 环境变量",
    read_only=True,
    enabled=lambda: bool(os.environ.get(_KEY, "").strip()),
)
async def youcom_search(
    ctx: ToolContext,
    query: Annotated[str, Field(description="检索关键词或问题")],
    count: Annotated[int, Field(description="最多返回的结果条数（网页+新闻合计），默认 5，最大 20")] = 5,
    freshness: Annotated[
        Literal["day", "week", "month", "year"] | None,
        Field(description="结果时效过滤：day(一天内)、week(一周内)、month(一月内)、year(一年内)，不传则不限"),
    ] = None,
) -> str:
    count = min(count, 20) if count > 0 else 5
    params = {"query": query, "count": count} | ({"freshness": freshness} if freshness else {})
    response = await ctx.http.get(
        API_URL, params=params, headers={"X-API-Key": os.environ[_KEY].strip()}, timeout=_TIMEOUT_SECONDS
    )
    if response.status_code != 200:
        # 不带响应体，里面可能有账号信息
        raise ToolError(f"搜索失败: You.com API 返回异常状态码: {response.status_code}")
    return _render(response.json(), count)


def _render(body: Any, count: int) -> str:
    """接口的 count 是网页、新闻各最多几条，合起来再截一次。"""
    results = body.get("results") or {}
    items = [*(results.get("web") or []), *(results.get("news") or [])][:count]
    if not items:
        return "未检索到相关结果，请尝试更换关键词。"
    blocks = []
    for number, item in enumerate(items, 1):
        lines = [f"{number}. {item.get('title') or '(无标题)'}"]
        if url := item.get("url"):
            lines.append(f"   链接: {url}")
        if excerpt := item.get("description") or next(iter(item.get("snippets") or []), ""):
            lines.append(f"   摘录: {excerpt}")
        blocks.append("\n".join(lines))
    return f"检索完成，共 {len(items)} 条结果：\n\n" + "\n\n".join(blocks)
