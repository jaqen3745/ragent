"""主对话模型。单一供应商，没有降级。"""

from openai import AsyncOpenAI, Timeout
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.profiles import merge_profile
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers import Provider
from pydantic_ai.providers.alibaba import AlibabaProvider
from pydantic_ai.providers.deepseek import DeepSeekProvider
from pydantic_ai.providers.openai import OpenAIProvider

from ragent_agent.config import AgentSettings, Settings

_CHAT_SUFFIX = "/chat/completions"
_CONNECT_SECONDS = 5.0
_PROVIDERS: dict[str, type[Provider]] = {"deepseek": DeepSeekProvider, "bailian": AlibabaProvider}


def build_chat_model(settings: Settings) -> OpenAIChatModel:
    chat = settings.agent.chat
    config = settings.ai.providers.get(chat.provider)
    if config is None:
        raise ValueError(f"agent.chat.provider 在 ai.providers 中不存在: {chat.provider}")
    endpoint = config.endpoint("chat")
    if not endpoint.endswith(_CHAT_SUFFIX):
        raise ValueError(f"{chat.provider} 的对话接口不是 OpenAI 兼容格式: {endpoint}")

    client = AsyncOpenAI(
        api_key=config.api_key or "none",
        base_url=endpoint.removesuffix(_CHAT_SUFFIX),
        # 配置里是总次数，1 表示不重试；SDK 默认会悄悄重试两次
        max_retries=max(settings.agent.max_retries - 1, 0),
    )
    provider = _PROVIDERS.get(chat.provider, OpenAIProvider)(openai_client=client)
    profile = merge_profile(
        provider.model_profile(chat.model),
        # 思考内容按 reasoning_content 原样带回。缺了它，DeepSeek 会拒绝带工具调用的历史
        OpenAIModelProfile(
            openai_chat_thinking_field="reasoning_content",
            openai_chat_send_back_thinking_parts="field",
            # 工具有可选参数，不符合严格模式“全部必填”的要求
            openai_supports_strict_tool_definition=False,
            # 退回回答时框架会加一条意见。不少模型只认开头那条系统消息，让它按用户消息发
            openai_chat_supports_multiple_system_messages=False,
        ),
    )
    return OpenAIChatModel(chat.model, provider=provider, profile=profile)


def chat_settings(settings: AgentSettings) -> OpenAIChatModelSettings:
    """主对话的思考强度和超时。挂在 Agent 上而不是模型上，否则摘要和记忆裁决也会跟着用最大强度。"""
    # 超时是“多久没收到数据”，不是总时长，还在出字的回答不会被掐断。不给的话 SDK 要等 10 分钟
    chosen = OpenAIChatModelSettings(timeout=Timeout(settings.idle_timeout_seconds, connect=_CONNECT_SECONDS))
    if effort := (settings.chat.reasoning_effort or "").strip():
        chosen["openai_reasoning_effort"] = effort
    return chosen
