"""MCP 业务工具。对应 Java 的 AgentMcpClients 和 McpToolProxy。"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastmcp import Client
from pydantic_ai.exceptions import ToolFailed

from ragent_agent.config import McpServer

log = logging.getLogger(__name__)

# 用户身份只走 _meta，不进工具参数，模型看不到也改不了。只适用于可信的内部调用
META_USER_ID = "com.nageoffer.ragent/userId"
CALL_FAILED = "工具调用失败，请稍后重试"
_CONNECT_SECONDS = 5
_CACHE_SECONDS = 30


@dataclass(frozen=True)
class RemoteTool:
    name: str
    description: str
    schema: dict[str, Any]
    # 服务端明确声明只读才是 True，没声明按写操作对待
    read_only: bool
    client: Client

    async def call(self, args: dict[str, Any], user_id: str) -> str:
        try:
            async with self.client:
                result = await self.client.call_tool(
                    self.name, args, meta={META_USER_ID: user_id}, raise_on_error=False
                )
        except Exception as e:
            # 异常里可能有内部地址，不能给模型看
            log.exception("MCP 工具调用异常, tool: %s", self.name)
            raise ToolFailed(CALL_FAILED) from e
        text = "".join(getattr(part, "text", "") for part in result.content)
        if result.is_error:
            raise ToolFailed(text or CALL_FAILED)
        return text


class McpServers:
    def __init__(self, servers: list[McpServer]):
        self._clients = {s.name: Client(_endpoint(s.url), init_timeout=_CONNECT_SECONDS) for s in servers}
        self._cache: dict[str, tuple[float, list[RemoteTool]]] = {}

    async def discover(self) -> dict[str, RemoteTool]:
        """所有服务提供的工具。某个服务连不上只损失它自己的工具；重名时以配置在前的为准。"""
        found: dict[str, RemoteTool] = {}
        for tools in await asyncio.gather(*(self._list(name) for name in self._clients)):
            for tool in tools:
                if tool.name in found:
                    log.warning("MCP 工具重名，保留配置在前的服务, tool: %s", tool.name)
                else:
                    found[tool.name] = tool
        return found

    async def _list(self, server: str) -> list[RemoteTool]:
        expires, tools = self._cache.get(server, (0.0, []))
        if time.monotonic() < expires:
            return tools
        client = self._clients[server]
        try:
            async with asyncio.timeout(_CONNECT_SECONDS), client:
                listed = await client.list_tools()
        except Exception as e:  # noqa: BLE001
            log.error("MCP 服务连接失败, server: %s, 原因: %s", server, e or type(e).__name__)
            return []
        tools = [
            RemoteTool(t.name, t.description or "", t.input_schema or {}, _is_read_only(t), client) for t in listed
        ]
        self._cache[server] = (time.monotonic() + _CACHE_SECONDS, tools)
        return tools

    @asynccontextmanager
    async def connected(self) -> AsyncIterator[None]:
        """一次运行期间保持连接，省得每次调用都重新握手。连不上也不影响运行，调用时会各自报错。"""
        async with AsyncExitStack() as stack:
            for name, client in self._clients.items():
                try:
                    await stack.enter_async_context(client)
                except Exception as e:  # noqa: BLE001
                    log.warning("MCP 服务连接失败, server: %s, 原因: %s", name, e or type(e).__name__)
            yield


def _endpoint(url: str) -> str:
    base = url.rstrip("/")
    return base if base.endswith("/mcp") else base + "/mcp"


def _is_read_only(tool: Any) -> bool:
    return bool(tool.annotations and tool.annotations.read_only_hint is True)
