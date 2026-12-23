import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ThinkingPart, UserPromptPart

from ragent_agent.config import Memory
from ragent_agent.memory import compactor as module
from ragent_agent.memory.compactor import Compactor
from ragent_agent.memory.history import split_summary, summary_message
from ragent_agent.memory.limits import MemoryLimits

LIMITS = MemoryLimits.of(Memory(context_window_chars=8000))


class Model:
    def __init__(self, reply):
        self.reply, self.sent = reply, None

    async def complete(self, messages, effort, purpose):
        self.sent = [p.content for m in messages for p in m.parts]
        self.effort = effort
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def make(monkeypatch):
    async def prompts(_):
        return {"AGENT_CONTEXT_COMPACTION": "最多 {summary_max_chars} 字"}

    monkeypatch.setattr(module, "load_prompts", prompts)

    def build(reply):
        model = Model(reply)
        # 没有数据库，留痕写入会失败，正好验证不影响压缩
        return Compactor(None, None, model, LIMITS), model

    return build


def turn(text: str, size: int = 900) -> list:
    return [ModelRequest([UserPromptPart(text)]), ModelResponse([ThinkingPart("想"), TextPart(text * size)])]


async def test_second_compaction_feeds_the_previous_summary(make):
    compactor, model = make("新摘要")
    history = [summary_message("旧摘要"), *turn("甲"), *turn("乙"), *turn("丙"), ModelRequest([UserPromptPart("丁")])]
    result = await compactor.compact(history, "u", "c")
    assert model.effort == "off"
    assert model.sent[:3] == ["最多 1500 字", "<previous_summary>\n旧摘要\n</previous_summary>", "甲"]
    assert "想" not in model.sent and "丁" not in model.sent
    assert split_summary(result)[0] == "新摘要"
    # 保留的部分从某一句提问开始，原样不动
    assert result[1:] == history[-len(result) + 1:]


@pytest.mark.parametrize("reply", [RuntimeError("超时"), "摘要"])
async def test_gives_up_without_touching_history(make, reply):
    compactor, model = make(reply)
    short = [*turn("甲"), ModelRequest([UserPromptPart("乙")])]
    long = [*turn("甲"), *turn("乙"), *turn("丙"), ModelRequest([UserPromptPart("丁")])]
    # 太短切不开；模型失败。两种都放弃，交给裁剪
    assert await compactor.compact(short, "u", "c") is None
    if isinstance(reply, Exception):
        assert await compactor.compact(long, "u", "c") is None
        assert model.sent
