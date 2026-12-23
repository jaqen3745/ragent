"""输入审核。在写任何表之前执行：被拒的原话不能进消息表，后台记忆学习会读那里。

拒绝和故障都不放行。日志不记用户原话。
"""

import json
import logging
import time
from enum import Enum

from ragent_agent.chat.store import ConversationStore
from ragent_agent.config import Settings
from ragent_agent.errors import ClientError, ServiceError
from ragent_agent.llm.router import STANDARD, ModelRouter
from ragent_agent.llm.text import load_prompt, strip_code_fence
from ragent_agent.tracing import DISABLED, Tracing

log = logging.getLogger(__name__)

BLOCKED = "抱歉，这个请求我无法处理。"
UNAVAILABLE = "本次未能完成安全检查，请稍后重试。"
_MAX_TOKENS = 100


class Risk(Enum):
    PROMPT_INJECTION = "提示词注入"
    PROHIBITED_CONTENT = "违规内容"


class InputGuard:
    def __init__(self, router: ModelRouter, store: ConversationStore, *, enabled: bool, tracing: Tracing = DISABLED):
        self._router = router
        self._store = store
        self._enabled = enabled
        self._tracing = tracing

    @staticmethod
    def is_enabled(settings: Settings) -> bool:
        kind = str(settings.get("ragent.input-guard.type", "llm")).lower()
        if kind not in ("llm", "none"):
            raise ValueError(f"ragent.input-guard.type={kind} 没有迁移到 Python，只支持 llm 和 none")
        return kind == "llm"

    async def check(self, user_id: str, conversation_id: str | None, task_id: str, question: str) -> None:
        """conversation_id 为空表示首轮，没有上一轮可参考。"""
        if not self._enabled:
            return
        begin = time.monotonic()
        try:
            previous = await self._store.previous_turn(conversation_id, user_id) if conversation_id else None
            risks = await self._detect(question, previous)
        except Exception as e:
            self._log("审核失败", "未判定", begin, user_id, task_id)
            log.error("输入审核出错, taskId: %s, 原因: %s", task_id, e or type(e).__name__)
            raise ServiceError(UNAVAILABLE) from e
        self._log("已拦截" if risks else "已放行", "、".join(r.value for r in risks) or "无", begin, user_id, task_id)
        if risks:
            raise ClientError(BLOCKED)

    async def _detect(self, question: str, previous: tuple[str, str] | None) -> list[Risk]:
        payload: dict = {}
        if previous:
            payload["previous_turn"] = {"user": previous[0], "assistant": previous[1]}
        payload["current_request"] = question
        messages = [
            {"role": "system", "content": load_prompt("input-risk-review")},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))},
        ]
        # fast 档会把询问规则和后果的正常咨询误判成违规，所以用 standard 档
        raw = await self._router.chat(messages, STANDARD, purpose="input_guard", temperature=0, max_tokens=_MAX_TOKENS)
        return parse_risks(raw)

    @staticmethod
    def _log(verdict: str, risk: str, begin: float, user_id: str, task_id: str) -> None:
        cost = int((time.monotonic() - begin) * 1000)
        log.info("用户请求%s, 风险: %s, 耗时: %dms, taskId: %s, userId: %s", verdict, risk, cost, task_id, user_id)


def parse_risks(raw: str) -> list[Risk]:
    """看不懂的输出一律报错，不能当成没有风险。异常里不带原文，原文可能含用户的话。"""
    try:
        data = json.loads(strip_code_fence(raw))
    except ValueError:
        raise ValueError("审核模型的输出不是 JSON") from None
    names = data.get("risks") if isinstance(data, dict) else None
    if not isinstance(names, list):
        raise TypeError("审核模型的输出缺少 risks 数组")
    unknown = [name for name in names if not isinstance(name, str) or name not in Risk.__members__]
    if unknown:
        raise ValueError("审核模型给出了未知的风险类别")
    return [Risk[name] for name in dict.fromkeys(names)]
