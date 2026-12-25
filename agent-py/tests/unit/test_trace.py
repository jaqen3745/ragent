"""trace 模式：收集、自动检查、定位。"""

import pytest
from pydantic_ai import Agent
from pydantic_ai.capabilities import Instrumentation
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from ragent_agent.config import Trace
from ragent_agent.knowledge.repository import KnowledgeRepository
from ragent_agent.retrieval.types import Chunk
from ragent_agent.trace.checks import ADOPT, CITE, find_issues, follow
from ragent_agent.trace.explain import Explainer, Layer
from ragent_agent.trace.recorder import RunTrace
from ragent_agent.tracing import Tracing, warn

IDS = {"user_id": "u", "conversation_id": "c", "task_id": "t", "reply_to": "q"}


def chunks(*ids: str, score: float = 0.5) -> list[Chunk]:
    return [Chunk(i, f"正文{i}", "kb", score, doc_name="制度.md", index=n) for n, i in enumerate(ids)]


@pytest.fixture
def tracing() -> Tracing:
    return Tracing(Trace(enabled=False), "test")


def recorded(tracing: Tracing, work) -> RunTrace:
    with tracing.run("ask", **IDS, recording=True) as root:
        work()
    trace = tracing.take(root)
    assert trace is not None
    return trace


def issues(trace: RunTrace) -> list[tuple[str, str]]:
    return [(issue.rule, issue.where) for issue in find_issues(trace)]


# ---------------------------------------------------------------- 开关
def test_nothing_is_recorded_unless_asked(tracing):
    assert tracing.instrumentation is None
    with tracing.run("ask", **IDS) as root, tracing.stage("recall") as stage:
        stage.keep(chunks("a"))
        assert not stage.span.is_recording()
        assert tracing.instrumentation is None
    assert tracing.take(root) is None


def test_recording_ends_with_the_run(tracing):
    with tracing.run("ask", **IDS, recording=True) as root:
        assert tracing.instrumentation is not None
    assert tracing.instrumentation is None
    assert tracing.take(root) is not None
    assert tracing.take(root) is None


# ---------------------------------------------------------------- 框架自动记录
async def test_any_tool_and_any_stage_show_up_without_extra_code(tracing):
    replies = iter([
        ModelResponse([ToolCallPart("brand_new_tool", {"city": "上海"})]),
        ModelResponse([ToolCallPart("broken_tool", {})]),
        ModelResponse([TextPart("晴")]),
    ])
    agent = Agent(FunctionModel(lambda messages, info: next(replies)),
                  capabilities=[Instrumentation(tracing.instrument(True))])

    @agent.tool_plain
    def brand_new_tool(city: str) -> str:
        with tracing.stage("brand_new_filter", chunks("a", "b")) as stage:
            stage.keep([])
        return f"{city}晴"

    @agent.tool_plain
    def broken_tool() -> str:
        raise ToolFailed("服务没响应")

    with tracing.run("ask", **IDS, recording=True) as root:
        await agent.run("天气")
    trace = tracing.take(root)
    tool = next(step for step in trace.spans if step.get("tool") == "brand_new_tool")
    assert "上海" in str(tool["input"]) and "上海晴" in str(tool["output"])
    assert sum(step.get("outputTokens", 0) > 0 for step in trace.spans if step["name"].startswith("chat ")) == 3
    found = find_issues(trace)
    assert any(i.rule == "全部筛掉" and i.where.endswith("brand_new_tool > brand_new_filter") for i in found)
    assert any(i.rule == "出错" and i.where.endswith("broken_tool") and "服务没响应" in i.text for i in found)


# ---------------------------------------------------------------- 自动检查
def test_only_the_innermost_failure_is_reported(tracing):
    def work():
        with pytest.raises(RuntimeError), tracing.stage("outer"), tracing.stage("inner"):
            raise RuntimeError("断了")

    assert issues(recorded(tracing, work)) == [("出错", "outer > inner"), ("没查就答", "ragent.run.ask")]


def test_empty_results_and_degradation(tracing):
    def work():
        with tracing.stage("search") as search:
            with tracing.stage("recall") as recall:
                recall.keep([])
            warn(search.span, "换了备用模型")
            search.keep([])

    # 外层的空结果是里面造成的，不重复报
    assert issues(recorded(tracing, work))[:2] == [("降级", "search"), ("没找到", "search > recall")]


# ---------------------------------------------------------------- 定位
def search(tracing: Tracing, recalled, ranked, kept, *, name: str = "search"):
    with tracing.stage(name) as outer:
        with tracing.stage("recall") as stage:
            stage.keep(recalled)
            tracing.content(stage.span, input={"question": "年假", "collections": ["kb"]})
        with tracing.stage("rerank", recalled) as stage:
            stage.keep(ranked)
        with tracing.stage("gate", ranked) as stage:
            stage.keep(kept)
        outer.keep(kept)


@pytest.mark.parametrize(("recalled", "ranked", "kept", "passed", "lost"), [
    ("ab", "ab", "ab", ("recall", "rerank", "gate", "search"), None),
    ("ab", "ab", "", ("recall", "rerank"), "gate"),
    ("ab", "b", "b", ("recall",), "rerank"),
    ("b", "b", "b", (), "recall"),
])
def test_follows_a_passage_to_the_step_that_lost_it(tracing, recalled, ranked, kept, passed, lost):
    trace = recorded(tracing, lambda: search(tracing, chunks(*recalled), chunks(*ranked, score=0.1), chunks(*kept)))
    [attempt] = follow(trace, {"a"})
    assert attempt.passed == passed
    assert (attempt.lost and attempt.lost["name"]) == lost


def test_parallel_recalls_are_one_attempt(tracing):
    """两路召回只要有一路找到，就看它后来去了哪里。"""
    def work():
        with tracing.stage("search") as outer:
            with tracing.stage("recall_words") as stage:
                stage.keep(chunks("a"))
            with tracing.stage("recall") as stage:
                stage.keep(chunks("b"))
            with tracing.stage("rerank", chunks("a", "b")) as stage:
                stage.keep(chunks("b"))
            outer.keep(chunks("b"))

    [attempt] = follow(recorded(tracing, work), {"a"})
    assert (attempt.passed, attempt.lost["name"]) == (("recall_words",), "rerank")


class Knowledge(KnowledgeRepository):
    def __init__(self, found):
        self.found = found

    async def find_phrase(self, phrase):
        return self.found

    async def rank_of(self, vector, chunk_id, collections):
        return 57


class Retrieval:
    async def active_collections(self):
        return {"kb": "m", "other": "m"}


class Router:
    async def embed(self, text, model):
        return [1.0, 0.0]


async def explain(trace: RunTrace, found) -> tuple[Layer, str]:
    verdict = await Explainer(Knowledge(found), Retrieval(), Router()).why(trace, "原话")
    return verdict.layer, "\n".join([verdict.summary, *verdict.details])


async def test_says_which_layer_is_to_blame(tracing):
    [target] = chunks("a")

    def run(kept: str, adopted: str = "", cited: str = "", recalled: str = "ab", conclude: bool = True):
        def work():
            search(tracing, chunks(*recalled), chunks(*recalled), chunks(*kept))
            if conclude and kept:
                for name, used in ((ADOPT, adopted), (CITE, cited)):
                    with tracing.stage(name, chunks(*kept)) as stage:
                        stage.keep(chunks(*used))
        return recorded(tracing, work)

    assert (await explain(run("ab"), []))[0] is Layer.DATA
    layer, text = await explain(run("ab"), [(target, False)])
    assert layer is Layer.DATA and "停用" in text
    layer, text = await explain(run("b", recalled="b"), [(target, True)])
    assert layer is Layer.RETRIEVAL and "每次都没有召回" in text and "排在第 57 名" in text
    layer, text = await explain(run(""), [(target, True)])
    assert layer is Layer.RETRIEVAL and "在“gate”这一步被筛掉" in text
    layer, text = await explain(run("ab"), [(target, True)])
    assert layer is Layer.JUDGEMENT and "没有采用" in text
    layer, text = await explain(run("ab", adopted="a"), [(target, True)])
    assert layer is Layer.JUDGEMENT and "写进了结论，但回答没有引用" in text
    assert (await explain(run("ab", adopted="a", cited="a"), [(target, True)]))[0] is Layer.ANSWER
    elsewhere = Chunk("a", "", "other", 0.0, doc_name="别处.md", index=0)
    assert "只查了 kb，它在 other" in (await explain(run("b", recalled="b"), [(elsewhere, True)]))[1]


async def test_word_search_misses_are_explained_by_the_missing_words(tracing):
    def work():
        with tracing.stage("recall_words") as stage:
            stage.keep([])
            tracing.content(stage.span, input={"question": "正文 年会", "collections": ["kb"], "words": ["正文", "年会"]})

    [target] = chunks("a")
    assert "原文里没有“年会”" in (await explain(recorded(tracing, work), [(target, True)]))[1]
