from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from ragent_agent.memory.history import (
    count_chars,
    find_cut,
    fold_steps,
    split_summary,
    summary_message,
    trim_tool_results,
    without_thinking,
)

EVICTABLE = frozenset({"search_knowledge"})


def ask(text: str) -> ModelRequest:
    return ModelRequest([UserPromptPart(text)])


def say(text: str) -> ModelResponse:
    return ModelResponse([TextPart(text)])


def cycle(call_id: str, result: str = "结" * 200, name: str = "search_knowledge", args='{"query":"问"}') -> list:
    return [
        ModelResponse([ThinkingPart("想"), ToolCallPart(name, args, tool_call_id=call_id)]),
        ModelRequest([ToolReturnPart(name, result, call_id)]),
    ]


def results(messages) -> dict[str, str]:
    return {p.tool_call_id: p.content for m in messages for p in m.parts if isinstance(p, ToolReturnPart)}


def test_count_covers_every_kind_of_text():
    messages = [ask("一二"), ModelResponse([ThinkingPart("三"), TextPart("四"), ToolCallPart("t", '{"a":1}')])]
    assert count_chars(messages) == 2 + 1 + 1 + 1 + 7


# ---------------------------------------------------------------- 裁剪
def test_trim_keeps_recent_cycles_and_current_turn():
    history = [ask("1"), *cycle("a"), *cycle("b"), *cycle("c"), say("答"), ask("2"), *cycle("d")]
    trimmed = results(trim_tool_results(history, EVICTABLE))
    # d 是本轮的，c 和 b 是最近两次往返
    assert [trimmed[i][:1] for i in "abcd"] == ["[", "结", "结", "结"]
    assert trimmed["a"] == '[历史工具结果已省略，原长 200 字符，原入参 {"query":"问"}，需要时换个参数再查]'
    # 传进来的历史不能被改动
    assert results(history)["a"] == "结" * 200


def test_trimmed_passages_can_still_be_read_by_number():
    # 任务自主时同样的查法会被拒绝，占位里要给出能用的办法
    found = "[E3] 第 1 段\n" + "文" * 200 + "\n[E5]\n" + "文" * 200 + "\n[E3]"
    history = [ask("1"), *cycle("a", found), *cycle("b"), *cycle("c"), say("答"), ask("2")]
    text = results(trim_tool_results(history, EVICTABLE))["a"]
    assert text.endswith("当时看到 E3、E5，要看原文用 read_knowledge 按编号读]")


def test_trim_can_reach_into_a_long_turn():
    """一轮走很多步时，本轮较早的也清理，没拿全结果的除外。"""
    pending = ModelResponse([ToolCallPart("search_knowledge", "{}", tool_call_id="p1"),
                             ToolCallPart("search_knowledge", "{}", tool_call_id="p2")])
    history = [ask("1"), pending, ModelRequest([ToolReturnPart("search_knowledge", "结" * 200, "p1")]),
               *cycle("a"), *cycle("b"), *cycle("c")]
    trimmed = results(trim_tool_results(history, EVICTABLE, keep_in_turn=2))
    assert {i: text[:1] for i, text in trimmed.items()} == {"p1": "结", "a": "[", "b": "结", "c": "结"}


def test_trim_skips_other_tools_short_results_and_already_trimmed():
    history = [ask("1"), *cycle("order", name="query_order"), *cycle("short", "短"), *cycle("x"), *cycle("y"), *cycle("z"),
               ask("2")]
    once = trim_tool_results(history, EVICTABLE)
    assert results(once)["order"] == "结" * 200
    assert results(once)["short"] == "短"
    assert results(once)["x"].startswith("[历史工具结果已省略")
    assert trim_tool_results(once, EVICTABLE) == once


def test_trim_protects_unanswered_batches():
    pending = ModelResponse([ToolCallPart("search_knowledge", "{}", tool_call_id="p1"),
                             ToolCallPart("search_knowledge", "{}", tool_call_id="p2")])
    history = [ask("1"), pending, ModelRequest([ToolReturnPart("search_knowledge", "结" * 200, "p1")]),
               *cycle("b"), *cycle("c"), ask("2")]
    assert results(trim_tool_results(history, EVICTABLE))["p1"] == "结" * 200


# ---------------------------------------------------------------- 切分
def test_long_turn_folds_whole_steps_but_never_business_results():
    turn = [ask("旧"), *cycle("0"), ask("新"), *cycle("1"), *cycle("2", name="query_order"), *cycle("3"), *cycle("4")]
    shorter, folded = fold_steps(turn, EVICTABLE, 1)
    assert folded == 2 and list(results(shorter)) == ["0", "2", "4"]
    # 调用和结果总是成对
    calls = [c.tool_call_id for m in shorter if isinstance(m, ModelResponse) for c in m.tool_calls]
    assert calls == ["0", "2", "4"]
    assert fold_steps(turn, EVICTABLE, 4) == (turn, 0)


def test_cut_lands_on_the_question_that_reaches_the_budget():
    history = [ask("一" * 10), say("二" * 10), ask("三" * 10), say("四" * 10), ask("五" * 10)]
    assert find_cut(history, 10) == 4
    assert find_cut(history, 11) == 2
    # 只剩第一句可切时等于没压，跳过
    assert find_cut(history, 31) is None


def test_cut_never_separates_calls_from_results():
    closed = ModelRequest([ToolReturnPart("t", "中断", "c"), UserPromptPart("换个问题")])
    history = [ask("一"), ModelResponse([ToolCallPart("t", "{}", tool_call_id="c")]), closed, say("答")]
    assert find_cut(history, 1) is None


def test_summary_round_trip_even_when_merged_with_next_question():
    plain = [ask("普通提问")]
    assert split_summary(plain) == (None, plain)
    summary = summary_message("要点")
    assert split_summary([summary, say("答")])[0] == "要点"
    merged = ModelRequest([*summary.parts, UserPromptPart("新问题")])
    text, rest = split_summary([merged, say("答")])
    assert text == "要点"
    assert [p.content for p in rest[0].parts] == ["新问题"]


def test_material_has_no_thinking_but_keeps_pairs():
    material = without_thinking([ask("1"), *cycle("a"), ModelResponse([ThinkingPart("只有思考")])])
    assert [type(p).__name__ for m in material for p in m.parts] == ["UserPromptPart", "ToolCallPart", "ToolReturnPart"]
