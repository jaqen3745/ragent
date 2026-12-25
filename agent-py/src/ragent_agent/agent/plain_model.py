"""用主对话模型做一次不带工具的问答，摘要和记忆裁决用。"""

import asyncio
from typing import Literal

from pydantic_ai.direct import model_request
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings

from ragent_agent.agent.completeness import IncompleteReply
from ragent_agent.tracing import DISABLED, Tracing

_TIMEOUT_SECONDS = 120

_JSON_MODE = ("bailian", "deepseek", "siliconflow")

# off：不思考。low：浅思考，记忆裁决要判断先后和对象，完全不想容易错
Effort = Literal["off", "low"]


class PlainModel:
    def __init__(self, model: OpenAIChatModel, provider: str, tracing: Tracing = DISABLED):
        self._tracing = tracing
        self._model = model
        self._provider = provider
        self.name = model.model_name

    async def complete(self, messages: list[ModelMessage], effort: Effort, purpose: str, *, as_json: bool = False) -> str:
        """回复不完整就抛异常，半截的摘要和裁决都不能用。as_json 让供应商保证格式，不支持的供应商只靠提示词。"""
        settings = OpenAIChatModelSettings(temperature=0.3, **_thinking(self._provider, effort))
        if as_json and self._provider in _JSON_MODE:
            settings["extra_body"] = {**(settings.get("extra_body") or {}), "response_format": {"type": "json_object"}}
        with self._tracing.purpose(purpose):
            async with asyncio.timeout(_TIMEOUT_SECONDS):
                response = await model_request(
                    self._model, messages, model_settings=settings, instrument=self._tracing.instrumentation or False
                )
        reason = (response.provider_details or {}).get("finish_reason")
        text = (response.text or "").strip()
        if reason != "stop" or not text:
            raise IncompleteReply(f"模型回复不完整，结束原因 {reason}，{len(text)} 字")
        return text


def _thinking(provider: str, effort: Effort) -> dict:
    """各家的思考开关不一样，不认识的字段发过去会报参数错误。"""
    if provider in ("deepseek", "hunyuan"):
        if effort == "off":
            return {"extra_body": {"thinking": {"type": "disabled"}}}
        return {"extra_body": {"thinking": {"type": "enabled"}}, "openai_reasoning_effort": "low"}
    if provider == "kimi":
        return {"openai_reasoning_effort": "low"}
    if provider in ("bailian", "siliconflow") and effort == "off":
        return {"extra_body": {"enable_thinking": False}}
    return {}
