import json

import pytest

from ragent_agent.config import load_settings


def test_reads_java_yaml_with_defaults():
    settings = load_settings(env={})
    assert settings.agent.chat.provider == "deepseek"
    assert settings.agent.max_iters == 40
    assert settings.agent.task.enabled
    # 收尾要赶在事件流超时之前
    assert settings.agent.task.max_seconds * 1000 < settings.agent.sse_timeout_ms
    assert settings.agent.memory.evictable_tools == [
        "search_knowledge", "read_knowledge", "browse_knowledge", "related_knowledge"]
    assert settings.ai.providers["bailian"].api_key == ""
    assert settings.ai.embedding.candidates[0].dimension == 1536
    assert settings.pg_params["dbname"] == "ragent"
    assert settings.redis_params["password"] == "123456"
    assert settings.get("rag.search.evidence.min-rerank-score") == 0.2


def test_env_and_json_override_like_spring():
    settings = load_settings(
        env={
            "BAILIAN_API_KEY": "k",
            "SPRING_DATASOURCE_URL": "jdbc:postgresql://127.0.0.1:55432/other?client_encoding=UTF8",
            "SPRING_DATA_REDIS_DATABASE": "3",
            "AGENT_MAXITERS": "3",
            "RAG_DEFAULT_DIMENSION": "768",
            "MODEL": "m1",
            "SPRING_APPLICATION_JSON": json.dumps(
                {
                    "agent": {"chat": {"provider": "bailian", "model": "${MODEL}", "reasoning-effort": ""}},
                    "rag": {"default": {"dimension": "1024"}},
                }
            ),
        }
    )
    assert (settings.pg_params["port"], settings.pg_params["dbname"]) == (55432, "other")
    assert settings.redis_params["db"] == 3
    assert settings.agent.max_iters == 3
    assert (settings.agent.chat.provider, settings.agent.chat.model) == ("bailian", "m1")
    assert settings.ai.providers["bailian"].endpoint("chat").endswith("/compatible-mode/v1/chat/completions")
    # JSON 盖过环境变量，引用它的地方跟着变
    assert settings.ai.embedding.candidates[0].dimension == 1024


@pytest.mark.parametrize("env", [{"AGENT_TRACE_MAXFIELDCHARS": "1023"}, {"AGENT_TRACE_MAXATTRIBUTECHARS": "4095"}])
def test_trace_limits_that_would_cut_everything_fail_at_startup(env):
    with pytest.raises(ValueError, match="greater than or equal"):
        load_settings(env=env).agent  # noqa: B018


def test_smallest_trace_limits_are_allowed():
    trace = load_settings(env={"AGENT_TRACE_MAXFIELDCHARS": "1024", "AGENT_TRACE_MAXATTRIBUTECHARS": "4096"}).agent.trace
    assert (trace.max_field_chars, trace.max_attribute_chars) == (1024, 4096)
