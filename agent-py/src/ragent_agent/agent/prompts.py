"""人设和提示词槽位。控制台改的是 t_agent_profile / t_agent_prompt，每次对话直接查库，改完即生效。"""

from psycopg_pool import AsyncConnectionPool

MAIN = "AGENT_MAIN"
KNOWLEDGE_TOOL = "KNOWLEDGE_TOOL_DESCRIPTION"
MEMORY_TOOL = "AGENT_MEMORY_TOOL_DESCRIPTION"
MEMORY_EXTRACTION = "AGENT_MEMORY_EXTRACTION"
COMPACTION = "AGENT_CONTEXT_COMPACTION"

_QUERY = """
WITH builtin AS (
    SELECT id FROM t_agent_profile WHERE builtin = 1 AND deleted = 0 ORDER BY create_time, id LIMIT 1
), active AS (
    SELECT id FROM t_agent_profile WHERE active = 1 AND deleted = 0 ORDER BY create_time, id LIMIT 1
)
SELECT slot_key, content FROM (
    SELECT p.slot_key, p.content, 0 AS rank FROM t_agent_prompt p JOIN builtin ON p.agent_id = builtin.id
     WHERE p.deleted = 0
    UNION ALL
    SELECT p.slot_key, p.content, 1 AS rank FROM t_agent_prompt p JOIN active ON p.agent_id = active.id
     WHERE p.deleted = 0
) slots ORDER BY rank
"""


async def load_prompts(pool: AsyncConnectionPool) -> dict[str, str]:
    """内置人设打底，生效人设里非空的槽位覆盖它。"""
    async with pool.connection() as conn:
        rows = await (await conn.execute(_QUERY)).fetchall()
    return {slot: content for slot, content in rows if content and content.strip()}
