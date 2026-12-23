"""工具的声明方式。和 Agent 框架无关，换框架时工具不用改。"""

import inspect
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, get_type_hints

import httpx
from pydantic import ConfigDict, TypeAdapter, ValidationError, create_model
from pydantic.json_schema import GenerateJsonSchema

if TYPE_CHECKING:
    from ragent_agent.tools.mall.store import Mall

log = logging.getLogger(__name__)


class ToolError(Exception):
    """没办成。文案会原样给模型看。"""


@dataclass(frozen=True)
class ToolContext:
    """每次调用时拿到的东西。"""

    user_id: str
    http: httpx.AsyncClient
    mall: "Mall"


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    read_only: bool
    schema: dict[str, Any]
    run: Callable[..., Awaitable[str]]
    parse: Callable[[dict[str, Any]], dict[str, Any]]
    # 条件不满足时不出现在工具清单里，比如没配 key。登记一个用不了的工具只会让模型白调一次
    enabled: Callable[[], bool]

    async def call(self, ctx: ToolContext, args: dict[str, Any]) -> str:
        return await self.run(ctx, **self.parse(args))


_tools: dict[str, Tool] = {}


def registered() -> dict[str, Tool]:
    return dict(_tools)


def tool(name: str, description: str, *, read_only: bool, enabled: Callable[[], bool] = lambda: True):
    """把一个 async 函数声明成工具。第一个参数固定是 ctx，其余的就是模型要填的参数。"""

    def declare(run: Callable[..., Awaitable[str]]) -> Callable[..., Awaitable[str]]:
        if name in _tools and _tools[name].run.__module__ != run.__module__:
            raise ValueError(f"工具重名: {name}（{_tools[name].run.__module__} 和 {run.__module__}）")
        schema, parse = _signature(name, run)
        _tools[name] = Tool(name, description, read_only, schema, run, parse, enabled)
        return run

    return declare


class _Schema(GenerateJsonSchema):
    """不自动补 title：title 是确认卡片上的字段名，没写就该显示参数名。"""

    def field_title_should_be_set(self, schema) -> bool:
        return False


def _signature(name: str, run: Callable[..., Any]) -> tuple[dict[str, Any], Callable[[dict[str, Any]], dict[str, Any]]]:
    hints = get_type_hints(run, include_extras=True)
    params = list(inspect.signature(run).parameters.values())[1:]
    fields = {p.name: (hints[p.name], ... if p.default is p.empty else p.default) for p in params}
    # 多传的参数直接忽略，不为此让整次调用失败；schema 里仍然声明不接受，模型一般不会自造
    model = create_model(name, __config__=ConfigDict(extra="ignore", str_strip_whitespace=True), **fields)
    full = TypeAdapter(model).json_schema(schema_generator=_Schema)
    properties = {key: _clean(spec, full.get("$defs", {})) for key, spec in full.get("properties", {}).items()}
    for key, spec in properties.items():
        if not spec.get("description"):
            raise ValueError(f"工具 {name} 的参数 {key} 没有写说明")
    schema = {
        "type": "object", "properties": properties, "required": full.get("required", []), "additionalProperties": False,
    }

    def parse(args: dict[str, Any]) -> dict[str, Any]:
        # 模型不想填的参数常常给个 null 或空字符串，当没给处理
        given = {k: v for k, v in args.items() if v is not None and not (isinstance(v, str) and not v.strip())}
        try:
            parsed = model.model_validate(given)
        except ValidationError as e:
            raise ToolError("参数不正确，没有执行：" + "；".join(_explain(error, properties) for error in e.errors())) from e
        return {p.name: getattr(parsed, p.name) for p in params}

    return schema, parse


def _clean(spec: Any, defs: dict[str, Any]) -> Any:
    """展开 $ref，去掉“可以是 null”和值为 null 的默认值，留下模型真正要看的。"""
    if isinstance(spec, list):
        return [_clean(item, defs) for item in spec]
    if not isinstance(spec, dict):
        return spec
    if "$ref" in spec:
        target = dict(defs[spec["$ref"].rsplit("/", 1)[-1]])
        target.pop("title", None)
        target.pop("description", None)
        spec = target | {k: v for k, v in spec.items() if k != "$ref"}
    if "anyOf" in spec:
        options = [o for o in spec["anyOf"] if o.get("type") != "null"]
        if len(options) == 1:
            spec = {**_clean(options[0], defs), **{k: v for k, v in spec.items() if k != "anyOf"}}
    return {k: _clean(v, defs) for k, v in spec.items() if not (k == "default" and v is None)}


def _explain(error: Any, properties: dict[str, Any]) -> str:
    where = ".".join(str(part) for part in error["loc"])
    top = properties.get(str(error["loc"][0]), {}) if error["loc"] else {}
    label = f"{where}（{top['title']}）" if top.get("title") else where
    match error["type"]:
        case "missing":
            return f"缺少 {label}，{top.get('description', '')}" if len(error["loc"]) == 1 else f"缺少 {label}"
        case "literal_error":
            return f"{label} 只能是 {'、'.join(map(str, top.get('enum', []))) or error['ctx']['expected']}"
        case "greater_than" | "greater_than_equal" | "less_than" | "less_than_equal" | "too_short":
            return f"{label} 超出范围"
        case _:
            return f"{label} 格式不对，{top.get('description', '')}" if len(error["loc"]) == 1 else f"{label} 格式不对"
