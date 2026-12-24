"""提示词模板和模型输出的清洗。"""

import re
from functools import cache
from importlib import resources

_BLANK_LINES = re.compile(r"\n{3,}")
_LEADING_FENCE = re.compile(r"^```[\w-]*\s*\n?")
_TRAILING_FENCE = re.compile(r"\n?```\s*$")


@cache
def load_prompt(name: str) -> str:
    return resources.files("ragent_agent").joinpath(f"prompts/{name}.st").read_text(encoding="utf-8")


def fill(template: str, slots: dict[str, str]) -> str:
    for key, value in slots.items():
        template = template.replace("{" + key + "}", value)
    return _BLANK_LINES.sub("\n\n", template).strip()


def render_prompt(name: str, slots: dict[str, str]) -> str:
    return fill(load_prompt(name), slots)


def strip_code_fence(raw: str) -> str:
    """模型常把 JSON 包在代码块里。"""
    text = raw.strip()
    if not text.startswith("```"):
        return _TRAILING_FENCE.sub("", text).strip()
    text = _LEADING_FENCE.sub("", text)
    closing = text.rfind("```")
    return (text if closing < 0 else text[:closing]).strip()
