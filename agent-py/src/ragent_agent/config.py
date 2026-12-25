"""配置。直接读 Java 的 application.yaml，两边只有一份，系统设置页显示的值才和这里一致。

覆盖规则照 Spring：环境变量（SPRING_DATASOURCE_URL 对应 spring.datasource.url）盖过文件，
SPRING_APPLICATION_JSON 再盖过环境变量。
"""

import json
import os
import re
from collections.abc import Mapping
from functools import cached_property
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

_PLACEHOLDER = re.compile(r"\$\{([^${}:]+)(?::([^${}]*))?\}")
_MAX_DEPTH = 10


def _kebab(name: str) -> str:
    return name.replace("_", "-")


class Section(BaseModel):
    model_config = ConfigDict(alias_generator=_kebab, populate_by_name=True, extra="ignore", frozen=True)


class ChatModel(Section):
    provider: str
    model: str
    reasoning_effort: str | None = None


class McpServer(Section):
    name: str
    url: str


class Mcp(Section):
    servers: list[McpServer] = []


class MallSettings(Section):
    """比特严选演示商城的数据库，agent-py 自己建库建表。"""

    url: str = "jdbc:postgresql://127.0.0.1:5432/ragent_bit"
    username: str = "postgres"
    password: str = "postgres"
    order_timeout_minutes: int = Field(default=5, ge=1)
    scan_seconds: float = Field(default=60, gt=0)


class Memory(Section):
    context_window_chars: int = Field(default=1_200_000, ge=8000)
    summary_enabled: bool = True
    long_term_enabled: bool = True
    evictable_tools: list[str] = ["search_knowledge"]


class Skill(Section):
    resident: bool = False


class Trace(Section):
    enabled: bool = False
    capture_content: bool = True
    endpoint: str = ""
    public_key: str = ""
    secret_key: str = ""
    # 单个字段、单条属性最多记多少字
    max_field_chars: int = Field(default=32768, ge=1024)
    max_attribute_chars: int = Field(default=131072, ge=4096)
    service_version: str | None = None
    environment: str | None = None


class TaskSettings(Section):
    """任务自主：工作记忆、证据核对和执行保护。步数上限用 max-iters。"""

    # 关掉就是普通的工具循环，供对照
    enabled: bool = True
    # 一次运行的时限和 token 上限，到了就用已有的依据收尾
    max_seconds: float = Field(default=600, gt=0)
    max_tokens: int = Field(default=2_000_000, gt=0)
    # 连续几步没有新进展就提醒，再到几步就强制收尾
    stall_warn: int = Field(default=3, ge=1)
    stall_stop: int = Field(default=8, ge=2)
    # 收尾前另外请模型核对原话撑不撑得起结论
    verify_claims: bool = True
    # 列过计划的任务，写好的回答核对完再显示。默认边写边显示，写完再核对，有错在末尾更正
    hold_answer: bool = False

    @model_validator(mode="after")
    def check(self):
        if self.stall_warn >= self.stall_stop:
            raise ValueError(f"agent.task 配置有误：stall-warn {self.stall_warn} 必须小于 stall-stop {self.stall_stop}")
        return self


class AgentSettings(Section):
    chat: ChatModel
    mcp: Mcp = Mcp()
    mall: MallSettings = MallSettings()
    max_iters: int = 10
    max_retries: int = 3
    idle_timeout_seconds: float = 90
    task: TaskSettings = TaskSettings()
    sse_timeout_ms: int = 900_000
    memory: Memory = Memory()
    skill: Skill = Skill()
    trace: Trace = Trace()


class Provider(Section):
    url: str
    api_key: str | None = None
    endpoints: dict[str, str] = {}

    def endpoint(self, kind: str) -> str:
        path = self.endpoints.get(kind)
        if not path:
            raise ValueError(f"供应商 {self.url} 没有配置 {kind} 接口")
        return self.url.rstrip("/") + path


class Candidate(Section):
    id: str
    provider: str
    model: str
    enabled: bool = True
    priority: int = 100
    dimension: int | None = None


class Tier(Section):
    candidates: list[str]
    timeout_ms: int


class ChatRouting(Section):
    candidates: list[Candidate]
    default_tier: str = "standard"
    tiers: dict[str, Tier]

    @model_validator(mode="after")
    def check(self):
        """配错了启动时就报，不等第一次用到。"""
        ids = [candidate.id for candidate in self.candidates]
        errors = [f"chat candidates 有重复的 id: {id}" for id in {id for id in ids if ids.count(id) > 1}]
        if self.default_tier not in self.tiers:
            errors.append(f"default-tier 引用了不存在的档位: {self.default_tier}")
        for name, tier in self.tiers.items():
            if not tier.candidates:
                errors.append(f"档位 {name} 没有候选模型")
            if tier.timeout_ms <= 0:
                errors.append(f"档位 {name} 的 timeout-ms 必须大于 0")
            errors += [f"档位 {name} 引用了没登记的模型: {id}" for id in tier.candidates if id not in ids]
        if errors:
            raise ValueError("ai.chat 配置有误：" + "；".join(errors))
        return self


class ModelGroup(Section):
    default_model: str
    candidates: list[Candidate]


class Selection(Section):
    failure_threshold: int = 2
    open_duration_ms: int = 30_000


class AiSettings(Section):
    providers: dict[str, Provider]
    selection: Selection = Selection()
    chat: ChatRouting
    embedding: ModelGroup
    rerank: ModelGroup
    # 图片识别
    vlm: ModelGroup | None = None


class MineruSettings(Section):
    """PDF、Word、PPT 的云端解析服务。"""

    api_url: str = "https://mineru.net/api/v4"
    api_key: str | None = None
    poll_interval_seconds: float = 5
    timeout_seconds: int = 300
    enable_table: bool = True
    enable_formula: bool = True
    ocr: bool = False
    language: str = "ch"
    # 每个进程同时解析几份
    concurrency_limit: int = Field(default=5, ge=1)


class ImageParse(Section):
    description_prompt: str
    max_output_tokens: int | None = None
    # 文档里的插图要不要识别
    embedded_describe_enabled: bool = True


class IngestionSettings(Section):
    """入库服务，Java 用口令调用它。"""

    service_token: str


class Settings:
    """解析后的整份配置。常用的段有类型，其余用 get 按路径取。"""

    def __init__(self, tree: Mapping[str, Any]):
        self._tree = tree

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self._tree
        for key in path.split("."):
            if not isinstance(node, Mapping) or key not in node:
                return default
            node = node[key]
        return default if node is None else node

    def _text(self, path: str) -> str | None:
        """YAML 会把 123456 这样的密码读成数字。"""
        value = self.get(path)
        return None if value is None else str(value)

    @cached_property
    def agent(self) -> AgentSettings:
        return AgentSettings.model_validate(self._tree["agent"])

    @cached_property
    def ai(self) -> AiSettings:
        return AiSettings.model_validate(self._tree["ai"])

    @cached_property
    def mineru(self) -> MineruSettings:
        return MineruSettings.model_validate(self.get("mineru", {}))

    @cached_property
    def image_parse(self) -> ImageParse:
        return ImageParse.model_validate(self.get("rag.image-parse"))

    @cached_property
    def ingestion(self) -> IngestionSettings:
        return IngestionSettings.model_validate(self.get("rag.ingestion"))

    @cached_property
    def pg_params(self) -> dict[str, Any]:
        source = "spring.datasource"
        return _pg_params(self.get(f"{source}.url"), self._text(f"{source}.username"), self._text(f"{source}.password"))

    @cached_property
    def mall_params(self) -> dict[str, Any]:
        mall = self.agent.mall
        return _pg_params(mall.url, mall.username, mall.password)

    @cached_property
    def redis_params(self) -> dict[str, Any]:
        return {
            "host": self.get("spring.data.redis.host", "127.0.0.1"),
            "port": int(self.get("spring.data.redis.port", 6379)),
            "password": self._text("spring.data.redis.password"),
            "db": int(self.get("spring.data.redis.database", 0)),
        }


def _pg_params(jdbc_url: str, user: str | None, password: str | None) -> dict[str, Any]:
    url = urlsplit(jdbc_url.removeprefix("jdbc:"))
    return {
        "host": url.hostname, "port": url.port or 5432, "dbname": url.path.lstrip("/"), "user": user, "password": password,
    }


def load_settings(path: Path | None = None, env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    path = path or Path(env.get("RAGENT_CONFIG", _default_path()))
    tree = yaml.safe_load(path.read_text(encoding="utf-8"))
    tree = _apply_env(tree, env, "")
    if extra := env.get("SPRING_APPLICATION_JSON"):
        tree = _merge(tree, json.loads(extra))
    return Settings(_resolve(tree, tree, env))


def _default_path() -> str:
    return str(Path(__file__).resolve().parents[3] / "bootstrap/src/main/resources/application.yaml")


def _apply_env(node: Any, env: Mapping[str, str], prefix: str) -> Any:
    """只覆盖文件里已有的标量键，列表不支持用环境变量改。"""
    if isinstance(node, dict):
        return {
            key: _apply_env(value, env, f"{prefix}_{key}" if prefix else str(key)) for key, value in node.items()
        }
    if isinstance(node, list):
        return node
    return env.get(prefix.replace("-", "").replace(".", "_").upper(), node)


def _merge(base: Any, extra: Any) -> Any:
    """对象逐键合并，列表整体替换。"""
    if isinstance(base, dict) and isinstance(extra, dict):
        return base | {key: _merge(base.get(key), value) for key, value in extra.items()}
    return extra


def _resolve(node: Any, root: Mapping[str, Any], env: Mapping[str, str]) -> Any:
    if isinstance(node, dict):
        return {key: _resolve(value, root, env) for key, value in node.items()}
    if isinstance(node, list):
        return [_resolve(value, root, env) for value in node]
    return _resolve_text(node, root, env) if isinstance(node, str) else node


def _resolve_text(text: str, root: Mapping[str, Any], env: Mapping[str, str]) -> str:
    lookup = Settings(root)

    def replace(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        value = env.get(name)
        if value is None:
            value = lookup.get(name)
        if value is None:
            value = default
        if value is None:
            raise ValueError(f"配置占位符没有取值: {name}")
        return str(value)

    for _ in range(_MAX_DEPTH):
        resolved = _PLACEHOLDER.sub(replace, text)
        if resolved == text:
            return text
        text = resolved
    raise ValueError(f"配置占位符嵌套过深: {text}")
