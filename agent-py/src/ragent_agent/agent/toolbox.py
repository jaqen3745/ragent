"""一次运行用到的工具：给模型的工具集，加上给前端展示用的信息。"""

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai.messages import ToolCallPart
from pydantic_ai.toolsets import AbstractToolset


@dataclass(frozen=True)
class ToolInfo:
    display_name: str
    needs_confirm: bool = False
    # 参数名 → 展示标签，按 schema 声明顺序
    labels: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Toolbox:
    toolsets: list[AbstractToolset[Any]] = field(default_factory=list)
    infos: dict[str, ToolInfo] = field(default_factory=dict)

    def display_name(self, name: str) -> str:
        info = self.infos.get(name)
        return info.display_name if info else name

    def needs_confirm(self, name: str) -> bool:
        info = self.infos.get(name)
        return info is not None and info.needs_confirm

    def confirm_call(self, call: ToolCallPart) -> dict[str, Any]:
        """确认卡片上的一项。没填的可选参数不展示，schema 没声明的参数排在后面，保证用户看得全。"""
        args = call.args_as_dict()
        labels = self.infos[call.tool_name].labels
        fields = [
            {"name": name, "label": labels.get(name, name), "value": text}
            for name in dict.fromkeys([*labels, *args])
            if (text := _display(args.get(name)))
        ]
        card: dict[str, Any] = {
            "toolCallId": call.tool_call_id,
            "name": call.tool_name,
            "displayName": self.display_name(call.tool_name),
        }
        if fields:
            card["fields"] = fields
        if args:
            card["arguments"] = json.dumps(args, ensure_ascii=False, indent=4)
        return card


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
