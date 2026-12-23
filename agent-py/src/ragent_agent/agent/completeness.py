"""模型回复的完整性校验。

流断在半截时，框架会把已经收到的部分当成完整回复，可能拿不完整的参数去执行工具。
规则照 Java 的 OpenAIStreamCompletionTransport：有工具调用只认 tool_calls，纯文字只认 stop。
"""

import json
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelResponse


class IncompleteReply(Exception):
    pass


class RequireCompleteReply(AbstractCapability[Any]):
    async def after_model_request(self, ctx: RunContext[Any], *, request_context, response: ModelResponse) -> ModelResponse:
        reason = (response.provider_details or {}).get("finish_reason")
        expected = "tool_calls" if response.tool_calls else "stop"
        if reason != expected:
            raise IncompleteReply(f"模型回复不完整，结束原因 {reason}")
        for call in response.tool_calls:
            if not _is_object(call.args):
                raise IncompleteReply(f"工具 {call.tool_name} 的参数不完整")
        return response


def _is_object(args: str | dict[str, Any] | None) -> bool:
    if not isinstance(args, str):
        return True
    if not args.strip():
        return True
    try:
        return isinstance(json.loads(args), dict)
    except ValueError:
        return False
