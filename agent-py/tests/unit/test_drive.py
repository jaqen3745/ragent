"""一次运行中途出错：自动从最近的进度再来，或者保住已有的内容。模型是假的。"""

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai import Agent, CancellationToken, ModelRetry, RunContext
from pydantic_ai.exceptions import ModelHTTPError, ModelServerError
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from ragent_agent.agent.hooks import SaveProgress
from ragent_agent.chat import service
from ragent_agent.chat.bridge import EventBridge
from ragent_agent.chat.facts import RunFacts
from ragent_agent.chat.service import ChatService, Run
from ragent_agent.config import TaskSettings
from ragent_agent.task.hooks import KeepTaskInMind
from ragent_agent.task.run import TaskRun
from ragent_agent.task.state import Plan, Workspace

LOOK, TALK, BROKEN = "look", "talk", "broken"


class Conversation:
    """plan 是模型每次被请求时怎么回：调工具、说完、说到一半断开、直接报错。"""

    def __init__(self, monkeypatch, *plan: Any):
        monkeypatch.setattr(service, "_RETRY_SECONDS", (0, 0))
        self.plan, self.looked, self.saved, self.events = list(plan), 0, [], []
        agent = Agent(FunctionModel(stream_function=self._reply), deps_type=object,
                      capabilities=[KeepTaskInMind(), SaveProgress()], retries={"output": 5})

        @agent.tool
        def look(ctx: RunContext[Any]) -> str:
            self.looked += 1
            return f"第 {self.looked} 次看到的"

        workspace = Workspace()
        workspace.begin("问题")
        self.task = TaskRun(workspace, TaskSettings(), None, max_steps=40, timeout_seconds=900)
        self.run = Run("u", "c", "t", "标题", "m", SimpleNamespace(agent=agent, request_limit=41), [], workspace,
                       {"user_prompt": "问题"}, None, RunFacts("t"), token=CancellationToken())
        view = SimpleNamespace(knows=lambda name: True, display_name=lambda name: name)
        self.bridge = EventBridge(lambda name, data: self.events.append((name, data)), self.run.facts, view,
                                  holds_batch=lambda names: False)

    async def _reply(self, messages, info):
        step = self.plan.pop(0)
        if step == LOOK:
            yield {0: DeltaToolCall(name="look", json_args="{}", tool_call_id=f"c{len(self.plan)}")}
        elif step == "say_and_look":
            yield "我查"
            yield "一下"
            yield {1: DeltaToolCall(name="look", json_args="{}", tool_call_id="c0")}
        elif step == TALK:
            yield "答完了"
        elif step == BROKEN:
            yield "说到一半"
            raise ModelServerError(500, "m")
        else:
            raise step

    async def drive(self):
        async def checkpoint(messages) -> None:
            self.saved.append(list(messages))

        deps = SimpleNamespace(task=self.task, checkpoint=checkpoint)
        return await ChatService._drive(ChatService.__new__(ChatService), self.run, self.bridge, deps)


async def test_goes_on_from_the_latest_progress(monkeypatch):
    # 一共断了四次，但每走一步都重新计次
    down = ModelServerError(500, "m")
    chat = Conversation(monkeypatch, LOOK, down, down, LOOK, down, down, TALK)
    outcome = await chat.drive()
    assert not outcome.broken and chat.looked == 2
    # 工具结果都在，步数和提问都没有重来
    assert [type(m).__name__ for m in outcome.messages] == ["ModelRequest", "ModelResponse"] * 3
    assert chat.task.state.steps == 7
    # 每次请求前都存过，最后一次存的已经包含两次工具结果
    returned = [p for m in chat.saved[-1] for p in m.parts if isinstance(p, ToolReturnPart)]
    assert len(chat.saved) == 7 and len(returned) == 2


async def test_never_repeats_what_the_user_already_read(monkeypatch):
    chat = Conversation(monkeypatch, LOOK, BROKEN, TALK)
    outcome = await chat.drive()
    assert outcome.broken and chat.plan == [TALK]
    assert outcome.messages[-1].parts == [TextPart("说到一半")]


@pytest.mark.parametrize(("error", "left"), [(ModelHTTPError(400, "m"), 3), (ModelServerError(500, "m"), 1)])
async def test_gives_up_on_hopeless_or_lasting_failures(monkeypatch, error, left):
    chat = Conversation(monkeypatch, LOOK, *[error] * 4)
    outcome = await chat.drive()
    assert outcome.broken and len(chat.plan) == left
    # 进度还在，用户说“继续”能接上
    assert isinstance(outcome.messages[-1], ModelRequest) and chat.looked == 1


async def test_unchecked_answers_never_reach_the_user(monkeypatch):
    chat = Conversation(monkeypatch, TALK, LOOK, TALK)
    chat.task.plan(Plan.model_validate({"subgoals": [{"text": "一"}]}))
    chat.bridge._holds_answer = lambda: chat.task.holds_answer
    verdicts = [["还有一问没答"], []]

    @chat.run.active.agent.output_validator
    async def check(ctx, output):
        if problems := verdicts.pop(0):
            raise ModelRetry("\n".join(problems))
        return output

    outcome = await chat.drive()
    assert not outcome.broken and chat.looked == 1
    # 第一次写的被退回，用户没看到；第二次的核对通过后一起给
    assert [data["delta"] for name, data in chat.events if name == "message"] == []
    assert chat.bridge.final_answer() == "答完了"
    assert [data["delta"] for name, data in chat.events if name == "message"] == ["答完了"]
    assert chat.bridge.finish().content == "答完了"


async def test_words_before_a_tool_call_are_shown_as_usual(monkeypatch):
    chat = Conversation(monkeypatch, "say_and_look", TALK)
    chat.task.plan(Plan.model_validate({"subgoals": [{"text": "一"}]}))
    chat.bridge._holds_answer = lambda: chat.task.holds_answer
    await chat.drive()
    assert [data["delta"] for name, data in chat.events if name == "message"] == ["我查一下"]


def test_half_written_calls_are_not_kept():
    history = [ModelRequest([]), ModelResponse([TextPart("我查一下"), ToolCallPart("look", '{"a":')], state="interrupted")]
    assert service.without_partial_calls(history)[-1].parts == [TextPart("我查一下")]
    assert service.resumable(history) == history[:1]
    waiting = [ModelRequest([]), ModelResponse([ToolCallPart("look", "{}")])]
    assert service.without_partial_calls(waiting) == waiting and service.resumable(waiting) is None
