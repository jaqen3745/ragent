"""业务工具。

加一个工具：在这个目录下（可以建子目录）写一个 async 函数，加上 @tool，重启后自动加载。
然后在控制台的意图树里加一个 MCP 节点指向它的名字，Agent 才会用。

    @tool("weather_query", "查询城市天气", read_only=True)
    async def weather_query(ctx: ToolContext, city: Annotated[str, Field(description="城市名称")]) -> str:
        ...
        return "给模型看的文字"

- 参数说明写在签名里，模型看到的就是它。有默认值的是可选参数。写操作的参数再给个 title，确认卡片上显示它。
- read_only 必填。写操作会先让用户确认。
- 办不成就抛 ToolError，文案模型看得到，写清楚下一步该怎么办。其他异常只进日志，模型只会看到“调用失败”。
- 当前用户是 ctx.user_id。查数据必须带上它，不能让模型传用户。
"""

import importlib
import pkgutil

from ragent_agent.tools.base import Tool, registered


def load_tools() -> dict[str, Tool]:
    """导入这个目录下的全部模块，收集它们声明的工具。"""
    for module in pkgutil.walk_packages(__path__, f"{__name__}."):
        importlib.import_module(module.name)
    return registered()
