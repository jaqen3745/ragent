import json
from datetime import datetime, timedelta

import pytest

from ragent_agent.config import Memory
from ragent_agent.memory.edit import (
    CapacityExceeded,
    Decision,
    InvalidDecision,
    MemoryItem,
    plan_edit,
    render_memories,
)
from ragent_agent.memory.judge import parse_judgement
from ragent_agent.memory.limits import MemoryLimits
from ragent_agent.memory.repository import StoredMessage
from ragent_agent.memory.service import Outcome, Status

NOW = datetime(2026, 12, 23, 12)
OLD = [MemoryItem(str(i), f"旧{i}", f"m{i}", NOW) for i in (1, 2, 3)]


def decide(action: str, content: str = "", target: str | None = None, source: str = "s") -> Decision:
    return Decision(action, MemoryItem(None, content, source, NOW + timedelta(hours=1)), target)


def test_limits_follow_the_window():
    limits = MemoryLimits.of(Memory(context_window_chars=100_000))
    assert (limits.trim_above, limits.compact_above, limits.keep_recent) == (50_000, 80_000, 20_000)
    assert (limits.summary_max, limits.memory_max) == (6000, 1500)


# ---------------------------------------------------------------- 变更计算
def test_plan_lists_every_change():
    edit = plan_edit(OLD, [decide("ADD", "新"), decide("UPDATE", "改", "2"), decide("DELETE", target="3")], 1500)
    assert edit.changes == ["修改：旧2 → 改", "删除：旧3", "新增：新"]
    assert (edit.deletes, [u.id for u in edit.updates], [a.content for a in edit.additions]) == (["3"], ["2"], ["新"])
    assert not plan_edit(OLD, [], 1500)


def test_same_content_update_only_refreshes_the_source():
    edit = plan_edit(OLD, [decide("UPDATE", "旧1", "1")], 1500)
    assert edit.changes == [] and edit.updates[0].source_message_id == "s"


@pytest.mark.parametrize("decisions", [
    [decide("ADD", "新"), decide("DELETE", target="9")],
    [decide("UPDATE", "改", "1"), decide("DELETE", target="1")],
])
def test_one_bad_target_voids_the_whole_batch(decisions):
    with pytest.raises(InvalidDecision):
        plan_edit(OLD, decisions, 1500)


def test_replay_and_duplicates_write_nothing_twice():
    add = decide("ADD", "新")
    assert len(plan_edit(OLD, [add, add], 1500).additions) == 1
    already = [*OLD, MemoryItem("4", "新", "s", add.fact.expressed_at)]
    assert not plan_edit(already, [add], 1500)
    # 旧的那条同批删掉了，就不能再拿它来去重
    assert len(plan_edit(already, [decide("DELETE", target="4"), add], 1500).additions) == 1


def test_oldest_untouched_item_makes_room():
    fits_three = len(render_memories(["旧1", "旧2", "旧3"]))
    edit = plan_edit(OLD, [decide("UPDATE", "改1", "1"), decide("ADD", "新4")], fits_three)
    # 1 刚改过，不淘汰，轮到 2
    assert edit.deletes == ["2"]
    assert edit.changes[-1] == "容量已满，移除最早的一条：旧2"
    with pytest.raises(CapacityExceeded):
        plan_edit(OLD, [decide("ADD", "很长" * 500)], fits_three)


# ---------------------------------------------------------------- 裁决解析
SOURCES = [StoredMessage("s", "c", "user", "记住我喜欢黑色", NOW)]


def judged(*decisions: dict, explanation: str | None = "说明") -> str:
    return json.dumps({"decisions": list(decisions), "explanation": explanation}, ensure_ascii=False)


def test_parse_takes_time_from_the_source_message():
    raw = f"```json\n{judged({'action': 'add', 'content': ' 喜欢黑色 ', 'sourceMessageId': 's'})}\n```"
    assert parse_judgement(raw, SOURCES) == ([Decision("ADD", MemoryItem(None, "喜欢黑色", "s", NOW))], "说明")


@pytest.mark.parametrize("raw", [
    "不是 JSON", "[]", judged(explanation=None), judged(explanation=" "), '{"explanation":"x"}',
    judged({"action": "ADD", "content": "x", "sourceMessageId": "别人的消息"}),
    judged({"action": "KEEP", "content": "x", "sourceMessageId": "s"}),
    judged({"action": "ADD", "sourceMessageId": "s"}),
    judged({"action": "UPDATE", "content": "x", "sourceMessageId": "s"}),
    judged({"action": "DELETE", "sourceMessageId": "s"}),
    judged({"action": "ADD", "content": "长" * 501, "sourceMessageId": "s"}),
])
def test_parse_rejects_anything_incomplete(raw):
    with pytest.raises(InvalidDecision):
        parse_judgement(raw, SOURCES)


def test_outcome_never_claims_success_without_commit():
    assert "没有产生记忆变更" in Outcome(Status.COMMITTED, (), "已经记着").describe()
    assert "- 新增：a" in Outcome(Status.COMMITTED, ("新增：a",)).describe()
    for status in (Status.BUSY, Status.FAILED, Status.CAPACITY, Status.UNKNOWN):
        assert "整理完成" not in Outcome(status).describe()
