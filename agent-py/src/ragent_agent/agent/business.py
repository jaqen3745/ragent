"""业务工具清单：tools/ 目录里自己写的，加上外部 MCP 服务提供的。"""

import logging
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from pydantic_ai.exceptions import ToolFailed

from ragent_agent.agent.mcp import CALL_FAILED, McpServers
from ragent_agent.tools.base import Tool, ToolContext, ToolError
from ragent_agent.tools.mall.store import Mall

log = logging.getLogger(__name__)

_MALL_PACKAGE = "ragent_agent.tools.mall."


class BusinessTool(Protocol):
    name: str
    description: str
    schema: dict[str, Any]
    read_only: bool

    async def call(self, args: dict[str, Any], user_id: str) -> str: ...


@dataclass(frozen=True)
class LocalTool:
    tool: Tool
    http: httpx.AsyncClient
    mall: Mall

    @property
    def name(self) -> str:
        return self.tool.name

    @property
    def description(self) -> str:
        return self.tool.description

    @property
    def schema(self) -> dict[str, Any]:
        return self.tool.schema

    @property
    def read_only(self) -> bool:
        return self.tool.read_only

    @property
    def available(self) -> bool:
        return self.tool.enabled() and (self.mall.ready or not self.tool.run.__module__.startswith(_MALL_PACKAGE))

    async def call(self, args: dict[str, Any], user_id: str) -> str:
        try:
            return await self.tool.call(ToolContext(user_id, self.http, self.mall), args)
        except ToolError as e:
            raise ToolFailed(str(e)) from e
        except Exception as e:
            # 异常里可能有 SQL、内部地址，不能给模型看
            log.exception("工具执行异常, tool: %s", self.name)
            raise ToolFailed(CALL_FAILED) from e


class BusinessTools:
    def __init__(self, tools: Mapping[str, Tool], http: httpx.AsyncClient, mall: Mall, servers: McpServers):
        self._local = [LocalTool(tool, http, mall) for tool in tools.values()]
        self._servers = servers

    async def discover(self) -> dict[str, BusinessTool]:
        """现在能用的工具。重名时以自己写的为准。"""
        local: dict[str, BusinessTool] = {t.name: t for t in self._local if t.available}
        remote = await self._servers.discover()
        if same := sorted(local.keys() & remote.keys()):
            log.warning("外部 MCP 工具和自己写的重名，用自己写的: %s", same)
        return {**remote, **local}

    def connected(self) -> AbstractAsyncContextManager[None]:
        """一次运行期间保持和外部 MCP 服务的连接。"""
        return self._servers.connected()
