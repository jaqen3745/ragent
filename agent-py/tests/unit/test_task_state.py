"""工作记忆、来源登记和收尾检查。"""

import pytest

from ragent_agent.retrieval.types import Chunk
from ragent_agent.task.citations import CitationFilter, render_sources
from ragent_agent.task.ledger import Ledger
from ragent_agent.task.review import assess, review
from ragent_agent.task.state import (
    ChangeRejected,
    Outcome,
    Resume,
    Standing,
    StateChange,
    TaskState,
    Workspace,
)

LEAVE = "正式员工每年享有 **10 天** 年休假，\n试用期员工不享有。"
NEW = "自 2026 年起，年休假调整为 12 天。"


def chunk(id: str, text: str, index: int = 0, doc: str = "d1") -> Chunk:
    return Chunk(id=id, text=text, collection="kb", score=1.0, doc_id=doc, doc_name=f"{doc}.md", index=index)


@pytest.fixture
def ledger() -> Ledger:
    ledger = Ledger()
    ledger.add_passages([chunk("c1", LEAVE), chunk("c2", NEW, 3, "d2")])
    return ledger


def quote(source: str, text: str) -> dict:
    return {"source": source, "quote": text}


OLD_DAYS, NEW_DAYS = quote("E1", "每年享有 10 天年休假"), quote("E2", "调整为 12 天")


def changed(state: TaskState, ledger: Ledger, **change) -> TaskState:
    return state.apply(StateChange.model_validate(change), ledger, step=1)[0]


def claims(ledger: Ledger, *items: dict) -> TaskState:
    return changed(TaskState(goal="g"), ledger, claims=list(items))


# ---------------------------------------------------------------- 结论的状态
def test_standing_comes_from_evidence(ledger):
    state = claims(
        ledger,
        {"id": "C1", "text": "有原话", "support": [OLD_DAYS]},
        {"id": "C2", "text": "推出来的", "based_on": ["C1"]},
        {"id": "C3", "text": "猜的"},
        {"id": "C4", "text": "两边都有", "support": [OLD_DAYS], "against": [NEW_DAYS]},
        {"id": "C5", "text": "只有反对", "against": [NEW_DAYS]},
        {"id": "C6", "text": "靠被否定的推出来", "based_on": ["C5"]},
        {"id": "C7", "text": "不要了", "support": [OLD_DAYS], "withdrawn": True},
        {"id": "C8", "text": "靠猜的推出来", "based_on": ["C3"]},
    )
    assert state.standings() == {
        "C1": Standing.CONFIRMED, "C2": Standing.INFERRED, "C3": Standing.HYPOTHESIS, "C4": Standing.DISPUTED,
        "C5": Standing.REFUTED, "C6": Standing.SHAKEN, "C7": Standing.WITHDRAWN, "C8": Standing.HYPOTHESIS,
    }


def test_withdrawing_a_premise_shakes_everything_built_on_it(ledger):
    state = claims(
        ledger, {"id": "C1", "text": "甲", "support": [OLD_DAYS]}, {"id": "C2", "text": "乙", "based_on": ["C1"]},
        {"id": "C3", "text": "丙", "based_on": ["C2"]}, {"id": "C4", "text": "丁", "based_on": ["C1"], "support": [NEW_DAYS]},
    )
    after, changes = state.apply(StateChange.model_validate({"claims": [{"id": "C1", "withdrawn": True}]}), ledger, 2)
    assert changes == ["结论 C1：有依据 → 已撤回", "结论 C2：推断 → 前提已动摇", "结论 C3：推断 → 前提已动摇"]
    # 自己有原话的不受影响
    assert after.standing("C4") is Standing.CONFIRMED


def test_contradiction_holds_on_both_sides_until_one_falls(ledger):
    state = claims(ledger, {"id": "C1", "text": "10 天", "support": [OLD_DAYS]},
                   {"id": "C2", "text": "12 天", "support": [NEW_DAYS], "conflicts_with": ["C1"]})
    assert set(state.standings().values()) == {Standing.DISPUTED}
    settled = changed(state, ledger, claims=[{"id": "C1", "withdrawn": True, "note": "旧规定"}])
    assert settled.standing("C2") is Standing.CONFIRMED


def test_dropping_the_only_source_turns_a_claim_back_into_a_guess(ledger):
    state = claims(ledger, {"id": "C1", "text": "甲", "support": [OLD_DAYS]})
    assert changed(state, ledger, claims=[{"id": "C1", "drop_sources": ["E1"]}]).standing("C1") is Standing.HYPOTHESIS


def test_failed_check_stops_counting_until_the_claim_is_reworded(ledger):
    state = claims(ledger, {"id": "C1", "text": "甲", "support": [OLD_DAYS]})
    state.claims["C1"].support[0].verdict = "fails"
    assert state.standing("C1") is Standing.HYPOTHESIS
    assert changed(state, ledger, claims=[{"id": "C1", "text": "甲，仅限正式员工"}]).standing("C1") is Standing.CONFIRMED


@pytest.mark.parametrize(("change", "message"), [
    ({"claims": [{"id": "C1", "text": "甲", "support": [quote("E1", "每年 15 天")]}]}, "找不到这句原话"),
    ({"claims": [{"id": "C1", "text": "甲", "support": [quote("E9", "10 天")]}]}, "没有编号为 E9 的来源"),
    ({"claims": [{"id": "C1", "text": "甲", "support": [quote("E1", "**")]}]}, "要给出原话"),
    ({"claims": [{"id": "C1"}]}, "是新的，要写 text"),
    ({"claims": [{"id": "C1", "text": "甲", "based_on": ["C2"]}, {"id": "C2", "text": "乙", "based_on": ["C1"]}]}, "成了圈"),
    ({"claims": [{"id": "C1", "text": "甲", "based_on": ["C7"]}]}, "C7 不存在"),
    ({"claims": [{"id": "C1", "text": "甲", "subgoal": "S3"}]}, "子目标 S3 不存在"),
    ({"subgoals": [{"id": "S1", "text": "一", "after": ["S1"]}]}, "成了圈"),
])
def test_one_bad_item_rejects_the_whole_batch(ledger, change, message):
    state = TaskState(goal="g")
    with pytest.raises(ChangeRejected, match=message):
        state.apply(StateChange.model_validate({"gaps": [{"id": "G1", "text": "好的"}], **change}), ledger, 1)
    assert not state.structured


def test_goal_cannot_be_touched(ledger):
    assert changed(TaskState(goal="原话"), ledger, goal="换一个").goal == "原话"


def test_rewording_is_not_progress(ledger):
    state = claims(ledger, {"id": "C1", "text": "甲"})
    after, changes = state.apply(StateChange.model_validate({"claims": [{"id": "C1", "text": "甲甲"}]}), ledger, 9)
    assert (changes, after.progressed_at, after.noted_at) == ([], 1, 9)


# ---------------------------------------------------------------- 来源
@pytest.mark.parametrize("text", ["每年享有 10 天年休假", "每年享有**10 天**年休假，试用期员工不享有", "正式员工……不享有。"])
def test_quote_may_differ_only_in_layout(ledger, text):
    assert ledger.check_quote("E1", text) is None


def test_numbers_are_stable_and_forgotten_texts_must_be_read_again(ledger):
    labels, fresh = ledger.add_passages([chunk("c2", NEW), chunk("c3", "新的")])
    assert (labels, fresh) == ({"c2": "E2", "c3": "E3"}, ["E3"])
    ledger.forget_texts(["E2"])
    assert "重新读" in ledger.check_quote("E1", "10 天")
    assert ledger.check_quote("E2", "12 天") is None
    ledger.add_passages([chunk("c1", LEAVE)])
    assert ledger.check_quote("E1", "10 天") is None


def test_same_tool_result_is_not_new(ledger):
    assert ledger.add_result("查订单", "已发货") == ("E3", True)
    assert ledger.add_result("查订单", "已发货") == ("E3", False)
    assert ledger.add_result("查订单", "已签收") == ("E4", True)


# ---------------------------------------------------------------- 引用
def through(ledger: Ledger, *pieces: str) -> tuple[str, list[str]]:
    citations = CitationFilter(ledger.sources.__contains__)
    return "".join(map(citations.feed, pieces)) + citations.flush(), citations.cited


@pytest.mark.parametrize(("pieces", "expected"), [
    (("年假 12 天[E2]。",), "年假 12 天[E2]。"),
    (("年假 12 天[", "E", "2", "]。"), "年假 12 天[E2]。"),
    (("年假 12 天[E99]。",), "年假 12 天。"),
    (("年假[E1、E99，", "E2]。"), "年假[E1][E2]。"),
    (("见【E1】",), "见[E1]"),
    (("数组 a[", "0] 和 [链接](x)"), "数组 a[0] 和 [链接](x)"),
    (("停在半截[E",), "停在半截[E"),
])
def test_only_real_sources_get_through(ledger, pieces, expected):
    assert through(ledger, *pieces)[0] == expected


def test_source_list_quotes_what_the_claim_relied_on(ledger):
    state = claims(ledger, {"id": "C1", "text": "甲", "support": [OLD_DAYS]})
    ledger.add_result("查订单", '{"内部字段": 1}')
    text = render_sources(["E3", "E2", "E1"], ledger, state)
    assert text.splitlines()[-3:] == [
        "- [E1] 《d1.md》第 1 段：“每年享有 10 天年休假”", f"- [E2] 《d2.md》第 4 段：“{NEW}”", "- [E3] 系统数据：查订单",
    ]
    assert render_sources([], ledger, state) == ""


# ---------------------------------------------------------------- 收尾
def described(ledger: Ledger, kind: str) -> TaskState:
    """几种典型的结局。"""
    solid = {"id": "C1", "text": "甲", "support": [OLD_DAYS]}
    change = {
        "solved": {"subgoals": [{"id": "S1", "text": "一", "status": "done"}], "claims": [solid]},
        "half": {"claims": [solid], "gaps": [{"id": "G1", "text": "缺", "status": "unavailable"}]},
        "guess": {"claims": [solid, {"id": "C2", "text": "猜"}]},
        "clash": {"claims": [solid | {"against": [NEW_DAYS]}]},
        "nothing": {"gaps": [{"id": "G1", "text": "缺", "status": "unavailable"}]},
        "open": {"subgoals": [{"id": "S1", "text": "一"}], "claims": [solid]},
        "shaken": {"claims": [{"id": "C1", "text": "甲", "against": [NEW_DAYS]}, {"id": "C2", "text": "乙", "based_on": ["C1"]}]},
    }[kind]
    return changed(TaskState(goal="g"), ledger, **change)


@pytest.mark.parametrize(("kind", "allowed", "refused"), [
    ("solved", Outcome.ANSWERED, Outcome.CONFLICTING),
    ("half", Outcome.PARTIAL, Outcome.ANSWERED),
    ("guess", Outcome.UNCERTAIN, Outcome.ANSWERED),
    ("clash", Outcome.CONFLICTING, Outcome.ANSWERED),
])
def test_declared_outcome_must_match_the_record(ledger, kind, allowed, refused):
    state = described(ledger, kind)
    assert review(state, allowed) == []
    assert review(state, refused)
    assert assess(state) is allowed


def test_unfinished_or_shaken_work_cannot_be_called_done(ledger):
    assert any("S1" in problem for problem in review(described(ledger, "open"), Outcome.ANSWERED))
    assert any("前提" in problem for problem in review(described(ledger, "shaken"), Outcome.UNCERTAIN))
    assert any("没有一条站得住" in problem for problem in review(described(ledger, "nothing"), Outcome.PARTIAL))


@pytest.mark.parametrize("outcome", [Outcome.INSUFFICIENT, Outcome.UNANSWERABLE])
def test_absence_needs_more_than_one_lookup(ledger, outcome):
    state = described(ledger, "nothing")
    move = {"step": 1, "tool": "t", "way": "a", "args": "", "signature": "", "status": "done"}
    state.moves = [TaskState.model_validate({"goal": "", "moves": [move]}).moves[0] for _ in range(2)]
    assert any("只查过一次" in problem for problem in review(state, outcome))
    state.moves[1].way = "b"
    assert review(state, outcome) == []


def test_unanswerable_is_refused_when_something_was_established(ledger):
    assert any("应该是 partial" in p for p in review(described(ledger, "half"), Outcome.UNANSWERABLE))


def test_simple_questions_are_judged_by_what_was_found(ledger):
    state = TaskState(goal="g")
    assert assess(state) is Outcome.ANSWERED
    move = {"step": 1, "tool": "t", "way": "t", "args": "", "signature": "", "status": "done"}
    assert assess(TaskState.model_validate({"goal": "g", "moves": [move]})) is Outcome.INSUFFICIENT
    assert assess(TaskState.model_validate({"goal": "g", "moves": [move | {"sources": ["E1"]}]})) is Outcome.ANSWERED


# ---------------------------------------------------------------- 接着做
def started(ledger: Ledger) -> Workspace:
    """任务已经开始，并且看过那两段原文。"""
    workspace = Workspace(ledger=ledger)
    workspace.begin("查年假")
    ledger.add_passages([chunk("c1", LEAVE), chunk("c2", NEW, 3, "d2")])
    return workspace


def test_unfinished_task_survives_small_talk_and_can_be_resumed(ledger):
    workspace = started(ledger)
    workspace.task = changed(workspace.task, ledger, claims=[{"id": "C1", "text": "甲", "support": [OLD_DAYS]}])
    workspace.task.steps = 5
    workspace.begin("谢谢")
    workspace.begin("把刚才那件事做完")
    # 要接着用的依据还在，没引用过的不留
    assert (ledger.sources["E1"].text, ledger.sources["E2"].text) == (LEAVE, None)
    assert workspace.resume(Resume.UNFINISHED)
    assert (workspace.task.goal, workspace.task.followups, workspace.task.steps) == ("查年假", ["把刚才那件事做完"], 5)
    assert workspace.unfinished is None and workspace.previous.goal == "谢谢"
    assert not workspace.resume(Resume.UNFINISHED)


@pytest.mark.parametrize("text", ["继续", " 请继续。", "接着做吧", "继续刚才的"])
def test_going_on_needs_no_judgement(ledger, text):
    workspace = started(ledger)
    workspace.begin(text)
    assert (workspace.task.goal, workspace.task.followups) == ("查年假", [text])
    # 有没做完的就接没做完的，不接中间那句闲聊
    workspace.task = changed(workspace.task, ledger, subgoals=[{"id": "S1", "text": "天数"}])
    workspace.begin("谢谢")
    assert workspace.begin(text).goal == "查年假"


def test_an_answer_to_a_question_keeps_the_original_question_in_sight(ledger):
    workspace = started(ledger)
    assert workspace.begin("上海").goal == "上海"
    assert workspace.said == ["查年假"]
    workspace.begin("下周三")
    assert workspace.said == ["查年假", "上海"]
    # 没列过计划的也能接上
    assert workspace.resume(Resume.LAST) and workspace.task.goal == "上海"
    for text in "甲乙丙丁":
        workspace.begin(text)
    assert workspace.said == ["甲", "乙", "丙"]


def test_finished_task_is_not_offered_as_unfinished(ledger):
    workspace = started(ledger)
    workspace.task = changed(workspace.task, ledger, claims=[{"id": "C1", "text": "甲", "support": [OLD_DAYS]}])
    workspace.task.outcome = Outcome.ANSWERED
    workspace.begin("下一个问题")
    assert workspace.unfinished is None


def test_cited_passages_can_be_quoted_in_the_next_question(ledger):
    workspace = started(ledger)
    workspace.task.cited = ["E2"]
    workspace.begin("再问一句")
    assert (ledger.sources["E1"].text, ledger.sources["E2"].text) == (None, NEW)


def test_constraints_belong_to_the_conversation(ledger):
    workspace = started(ledger)
    assert workspace.limit(["只看 2026 年", "只看 2026 年"], []) == ["新增约束：只看 2026 年"]
    workspace.begin("下一个问题")
    assert workspace.constraints == ["只看 2026 年"]
    assert workspace.limit(["不超过 500 元"], ["只看 2026 年", "没提过的"]) == ["新增约束：不超过 500 元", "取消约束：只看 2026 年"]
    assert workspace.constraints == ["不超过 500 元"]


def test_workspace_round_trip(ledger):
    workspace = started(ledger)
    workspace.task = changed(workspace.task, ledger, claims=[{"id": "C1", "text": "甲", "support": [OLD_DAYS]}])
    assert Workspace.model_validate(workspace.model_dump(mode="json")) == workspace
