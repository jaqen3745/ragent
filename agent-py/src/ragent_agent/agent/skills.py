"""技能手册。

部分业务工具要先加载对应手册才能用：没加载时不出现在给模型的工具清单里，硬调也会被挡下。
手册有没有加载，看上下文里还有没有它的加载记录。手册被压缩带走后，工具跟着重新锁上。
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from psycopg_pool import AsyncConnectionPool
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ModelMessage, ToolReturn, ToolReturnPart

LOAD_SKILL = "load_skill"
LOAD_SKILL_DISPLAY = "加载技能手册"
LOCKED_MESSAGE = (
    "该工具尚未解锁。请根据当前任务，从 load_skill 的技能清单中选择并加载对应手册，再调用此工具。"
)
_LOADED_KEY = "ragent_loaded_skill"
_DESCRIPTION = """加载指定技能的流程手册，获取该类任务的处理步骤与注意事项。
当前任务符合下方某项技能的适用条件时，先加载对应手册，再按手册处理。
部分业务工具在关联手册加载后才会出现在可用工具中，不要仅凭当前工具清单判断是否支持该任务。
上下文里还能看到所需手册的完整正文就直接照做，不重复加载；看不到了再加载，摘要里提到已加载不算。

可用技能："""
_RESIDENT_HEADER = """# 已加载的技能手册
以下技能手册已全部加载，技能解锁的工具都已可用，不需要也无法再加载；当前任务符合某份手册的适用条件时，按该手册处理。"""


@dataclass(frozen=True)
class Skill:
    code: str
    name: str
    description: str
    content: str
    tools: tuple[str, ...] = ()


async def load_skills(pool: AsyncConnectionPool) -> list[Skill]:
    async with pool.connection() as conn:
        cursor = await conn.execute(
            "SELECT skill_code, name, description, content, tool_ids FROM t_agent_skill"
            " WHERE enabled = 1 AND deleted = 0 ORDER BY sort_order, id"
        )
        return [Skill(r[0], r[1], r[2] or "", r[3] or "", tuple(r[4] or ())) for r in await cursor.fetchall()]


def describe_skills(skills: Sequence[Skill]) -> str:
    return "\n".join([_DESCRIPTION, *(f"- {s.code}（{s.name}）：{s.description}" for s in skills)])


def skill_schema(skills: Sequence[Skill]) -> dict:
    return {
        "type": "object",
        "properties": {
            "skill_code": {
                "type": "string",
                "description": "技能标识，取值见本工具说明里的可用技能清单",
                "enum": [s.code for s in skills],
            }
        },
        "required": ["skill_code"],
        "additionalProperties": False,
    }


def open_skill(skills: Sequence[Skill], code: object) -> ToolReturn:
    code = code.strip() if isinstance(code, str) else ""
    if not code:
        raise ToolFailed("工具参数 skill_code 不能为空")
    skill = next((s for s in skills if s.code == code), None)
    if skill is None:
        raise ToolFailed(f"技能不存在或已停用：{code}，可用技能见本工具说明里的清单")
    text = f"已加载技能「{skill.name}」。以下是这类任务的处理手册，接下来按它执行：\n\n{skill.content}"
    return ToolReturn(text, metadata={_LOADED_KEY: skill.code})


def locked_tools(skills: Sequence[Skill], messages: Iterable[ModelMessage]) -> frozenset[str]:
    """一个工具挂在多份手册下时，加载了任意一份就放行。"""
    loaded = {
        part.metadata.get(_LOADED_KEY)
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart) and isinstance(part.metadata, dict)
    }
    unlocked = {tool for s in skills if s.code in loaded for tool in s.tools}
    return frozenset(tool for s in skills for tool in s.tools) - unlocked


def with_resident_skills(persona: str, skills: Sequence[Skill]) -> str:
    """常驻模式：手册直接写进人设，不挂 load_skill，工具全部放开。供测评对照。"""
    if not skills:
        return persona
    manuals = "\n\n---\n\n".join(
        f"技能「{s.name}」\n适用条件：{s.description}\n\n{s.content.strip()}" for s in skills
    )
    return f"{persona}\n\n{_RESIDENT_HEADER}\n\n{manuals}"
