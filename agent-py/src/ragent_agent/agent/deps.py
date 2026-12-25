from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic_ai.messages import ModelMessage

from ragent_agent.chat.facts import RunFacts
from ragent_agent.task.run import TaskRun


@dataclass
class RunDeps:
    """工具和钩子在运行中能拿到的上下文。"""

    user_id: str
    conversation_id: str
    question_message_id: str
    facts: RunFacts
    # 直接给前端发事件，用于不属于模型输出的提示
    notify: Callable[[str, Any], None]
    # 当前还没解锁的工具，每次请求模型前更新
    locked: frozenset[str] = frozenset()
    # 该用户的长期记忆，None 表示还没读
    memories: list[str] | None = None
    # 任务的工作记忆和执行保护，None 表示按普通的工具循环跑
    task: TaskRun | None = None
    # 存下到目前为止的进度，None 表示不用存
    checkpoint: Callable[[list[ModelMessage]], Awaitable[None]] | None = None
