"""主对话模型。对应 Java 的 AgentEngineConfiguration：单一供应商，没有降级。"""

from openai import AsyncOpenAI
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.profiles import merge_profile
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers import Provider
from pydantic_ai.providers.alibaba import AlibabaProvider
from pydantic_ai.providers.deepseek import DeepSeekProvider
from pydantic_ai.providers.openai import OpenAIProvider

from ragent_agent.config import AgentSettings, Settings

_CHAT_SUFFIX = "/chat/completions"
_PROVIDERS: dict[str, type[Provider]] = {"deepseek": DeepSeekProvider, "bailian": AlibabaProvider}
# 协议不是 OpenAI 兼容格式，没有搬
_UNSUPPORTED = {"zenmux-anthropic"}


def build_chat_model(settings: Settings) -> OpenAIChatModel:
    chat = settings.agent.chat
    if chat.provider in _UNSUPPORTED:
        raise ValueError(f"agent.chat.provider 暂不支持 {chat.provider}")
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
        ),
    )
    return OpenAIChatModel(chat.model, provider=provider, profile=profile)


def chat_settings(settings: AgentSettings) -> OpenAIChatModelSettings:
    """主对话的思考强度。挂在 Agent 上而不是模型上，否则摘要和记忆裁决也会跟着用最大强度。"""
    effort = (settings.chat.reasoning_effort or "").strip()
    return OpenAIChatModelSettings(openai_reasoning_effort=effort) if effort else OpenAIChatModelSettings()
