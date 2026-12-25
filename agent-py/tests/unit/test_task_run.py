"""执行保护，以及模型用的那组工具。知识库是假的。"""

from datetime import date
from types import SimpleNamespace

import pytest
from pydantic_ai.exceptions import ToolFailed

from ragent_agent.config import TaskSettings
from ragent_agent.knowledge.repository import Base, Document
from ragent_agent.knowledge.space import Found, Outline, Range, SearchFailed, fuse, sections_of
from ragent_agent.retrieval.types import Chunk
from ragent_agent.task.ledger import Source
from ragent_agent.task.render import render_task
from ragent_agent.task.run import TaskRun, versions
from ragent_agent.task.state import Outcome, Plan, Standing, Workspace
from ragent_agent.task.tools import TaskTools
from ragent_agent.task.verify import ClaimVerifier

DOCUMENT = Document("doc-1", "人事制度.md", "集团知识库", 3, date(2026, 3, 1))
TEXTS = ["# 年假\n每年 10 天。", "## 例外\n试用期没有年假。", "附则。"]


def passages(start: int = 0, count: int = 3) -> list[Chunk]:
    return [Chunk(f"c{i}", TEXTS[i], "kb", 1.0, doc_id="doc-1", doc_name="人事制度.md", index=i)
            for i in range(start, min(start + count, 3))]


class Space:
    """记下每次实际执行的查询。"""

    def __init__(self, found: Found | None = None):
        self.calls: list[tuple] = []
        self.found = found or Found(tuple(passages(0, 1)))
        self.others: list[Document] = []

    async def bases(self):
        return [Base("集团知识库", "kb", 1, ("人事（考勤和请假）",))]

    async def documents(self, collections=None, name=None, *, limit=50, offset=0):
        return ([DOCUMENT], 1) if not name or name in DOCUMENT.name else ([], 0)

    async def document(self, doc_id):
        return DOCUMENT

    async def outline(self, doc_id):
        return Outline(DOCUMENT, tuple(sections_of(passages())), False)

    async def read(self, doc_id, start, count):
        self.calls.append(("read", start, count))
        return passages(start, count)

    async def search(self, query, keywords, within, limit):
        self.calls.append((query, keywords, within, limit))
        if isinstance(self.found, Exception):
            raise self.found
        return self.found

    async def mentioned(self, chunks):
        return self.others

    async def related(self, chunk_id):
        return []


def new_run(*, max_steps: int = 40, verifier=None, timeout: float = 900, **settings) -> TaskRun:
    workspace = Workspace()
    workspace.begin("年假有几天")
    run = TaskRun(workspace, TaskSettings(**settings), verifier, max_steps=max_steps, timeout_seconds=timeout)
    run.enter_step(1, 0)
    return run


class Kit:
    def __init__(self, run: TaskRun | None = None, found: Found | None = None):
        self.run, self.space = run or new_run(), Space(found)
        self.tools = TaskTools(self.space)
        self.ctx = SimpleNamespace(deps=SimpleNamespace(task=self.run))

    async def __call__(self, tool: str, /, **args) -> str:
        return await getattr(self.tools, tool)(self.ctx, **args)


# ---------------------------------------------------------------- 上限
def test_each_limit_stops_the_run(monkeypatch):
    run = new_run(max_steps=3)
    run.enter_step(3, 0)
    assert run.stop_reason() is None
    run.enter_step(4, 0)
    assert run.stop_reason() == "steps"

    run = new_run(max_tokens=100)
    run.enter_step(2, 101)
    assert run.stop_reason() == "tokens"

    run = new_run(stall_warn=1, stall_stop=3)
    run.enter_step(3, 0)
    assert run.stop_reason() is None
    run.enter_step(4, 0)
    assert run.stop_reason() == "stall"

    # 事件流超时比配置的时限短时，以它为准，还要留出写回答的时间
    now = [0.0]
    monkeypatch.setattr("ragent_agent.task.run.time.monotonic", lambda: now[0])
    run = new_run(timeout=100, max_seconds=600)
    now[0] = 79
    assert run.stop_reason() is None
    now[0] = 81
    assert run.stop_reason() == "time"


async def test_new_content_resets_the_stall_count_and_stops_stay_final():
    kit = Kit(new_run(stall_warn=1, stall_stop=3))
    kit.run.enter_step(3, 0)
    await kit("search", query="年假")
    kit.run.enter_step(4, 0)
    assert kit.run.idle_steps == 0
    kit.run.enter_step(7, 0)
    assert kit.run.stop_reason() == "stall"
    await kit("read", document="D1", start=2)
    assert kit.run.stop_reason() == "stall"


# ---------------------------------------------------------------- 行动
async def test_same_search_runs_once():
    kit = Kit()
    first = await kit("search", query="年假 天数")
    assert "[E1] 第 1 段" in first and '<document id="D1">' in first
    again = await kit("search", query="年假  天数")
    assert "完全一样" in again and "E1" in again
    assert len(kit.space.calls) == 1
    # 多给了关键词就不算重复
    assert "没有新内容" in await kit("search", query="年假 天数", keywords=["年假"])
    assert [move.status for move in kit.run.state.moves] == ["done", "repeated", "done"]


async def test_search_passes_on_what_the_agent_asked_for():
    kit = Kit()
    await kit("search", query="年假", knowledge_bases=["集团知识库"], limit=99)
    await kit("browse")
    await kit("search", keywords=["年假", " "], documents="D1")
    assert kit.space.calls == [
        ("年假", [], Range(collections=("kb",)), 20), ("", ["年假"], Range(doc_ids=("doc-1",)), None),
    ]
    with pytest.raises(ToolFailed, match="没有叫“外星”的知识库，现有：集团知识库"):
        await kit("search", query="年假", knowledge_bases=["外星"])
    with pytest.raises(ToolFailed, match="没有编号为 D9 的文档"):
        await kit("search", query="年假", documents=["D9"])
    with pytest.raises(ToolFailed, match="至少给一个"):
        await kit("search", query=" ")


async def test_failed_weak_and_empty_searches_read_differently():
    kit = Kit(found=SearchFailed())
    with pytest.raises(ToolFailed, match="不代表没有资料"):
        await kit("search", query="年假")
    # 没查成的可以原样重试
    kit.space.found = Found(nearest=tuple(passages(1, 1)))
    text = await kit("search", query="年假")
    assert "没有足够相关的内容。最接近的是D1《人事制度.md》" in text and "试用期" not in text
    kit.space.found = Found()
    assert (await kit("search", query="别的")).startswith("没有找到")
    # 都不算有收获，也没有登记来源
    assert [(m.status, m.fresh) for m in kit.run.state.moves] == [("failed", 0), ("done", 0), ("done", 0)]
    assert kit.run.ledger.sources == {}


async def test_incomplete_search_may_run_again():
    kit = Kit(found=Found(tuple(passages(0, 1)), complete=False))
    assert "结果可能不全" in await kit("search", query="年假")
    assert "没有再执行" not in await kit("search", query="年假")


async def test_documents_named_in_the_text_can_be_opened_at_once():
    kit = Kit()
    kit.space.others = [Document("doc-2", "考勤办法.md", "集团知识库", 5)]
    text = await kit("search", query="年假")
    assert '<document id="D1">' in text and "原文提到的其他资料，可以直接读：D2《考勤办法.md》" in text
    await kit("read", document="D2")
    assert kit.run.ledger.documents["D2"] == "doc-2"


async def test_reading_goes_around_a_passage_and_may_repeat():
    kit = Kit()
    await kit("search", query="年假")
    text = await kit("read", passage="E1", count=2)
    assert "试用期没有年假" in text and "全文共 3 段，这里到第 2 段，后面还有，接着读用 start=3" in text
    assert "没有新内容" in await kit("read", passage="E1", count=2)
    assert "只有 3 段" in await kit("read", document="D1", start=9)
    assert len(kit.space.calls) == 4


async def test_browsing_shows_documents_then_sections():
    kit = Kit()
    text = await kit("browse")
    assert "- 集团知识库，1 份文档。内容：人事（考勤和请假）" in text
    assert "- D1《人事制度.md》，集团知识库，3 段，入库更新于 2026-03-01" in text
    outline = await kit("browse", document="D1")
    assert "- 年假（第 1 段）\n  - 例外（第 2 段）" in outline
    assert "没有符合条件的文档" in await kit("browse", name="不存在")


async def test_failures_hide_details_and_can_be_retried():
    kit = Kit()

    works, kit.space.found = kit.space.found, RuntimeError("password=secret")
    with pytest.raises(ToolFailed) as failed:
        await kit("search", query="年假")
    assert "secret" not in str(failed.value)
    kit.space.found = works
    assert "[E1]" in await kit("search", query="年假")


# ---------------------------------------------------------------- 认知和收尾
FACT = {"kind": "fact", "text": "年假 10 天", "quotes": [{"source": "E1", "quote": "每年 10 天"}]}


async def test_record_then_finish():
    kit = Kit()
    await kit("search", query="年假")
    assert await kit("note", **FACT, based_on=None) == "已记录：\n- 新增结论 C1（有依据）：年假 10 天"
    with pytest.raises(ToolFailed, match="没有记录：E1 里找不到这句原话"):
        await kit("note", **FACT | {"quotes": [{"source": "E1", "quote": "20 天"}]})
    with pytest.raises(ToolFailed, match="格式不对，没有记录：kind"):
        await kit("note", kind="别的", text="乱写")
    assert "矛盾" in await kit("finish", outcome="conflicting")
    assert "可以写回答了，完成情况：完整回答" in await kit("finish", outcome="answered")
    # 之后又有变化，要重新核对
    await kit("note", kind="missing", text="还缺")
    assert kit.run.state.outcome is None


async def test_plan_accepts_plain_sentences():
    kit = Kit()
    text = await kit("plan", subgoals=["查天数", {"text": "查例外", "id": None}], constraints=["只看正式员工"])
    assert text == "已记录：\n- 新增约束：只看正式员工\n- 新增子目标 S1：查天数\n- 新增子目标 S2：查例外"
    with pytest.raises(ToolFailed, match="没有 S7"):
        await kit("plan", subgoals=[{"id": "S7", "status": "done"}])


async def test_stubborn_claims_are_replaced_by_what_the_record_shows():
    kit = Kit()
    await kit("note", kind="missing", text="缺")
    for _ in range(3):
        assert "还不能" in await kit("finish", outcome="answered")
    assert "依据不足" in await kit("finish", outcome="answered")
    assert kit.run.state.outcome is Outcome.INSUFFICIENT


async def test_unsupported_quote_is_caught_before_finishing():
    class Model:
        async def complete(self, messages, effort, purpose):
            return '```json\n{"results":[{"id":"C1","verdict":"no","reason":"说的是试用期"},{"id":"C2","verdict":"partly","reason":"没写天数"}]}\n```'

    kit = Kit(new_run(verifier=ClaimVerifier(Model())))
    await kit("read", document=kit.run.ledger.label_document("doc-1"))
    await kit("note", kind="fact", text="正式员工没有年假", quotes=[{"source": "E2", "quote": "试用期没有年假"}])
    await kit("note", kind="fact", text="试用期没有年假", quotes=[{"source": "E2", "quote": "试用期没有年假"}])
    text = await kit("finish", outcome="answered")
    assert "C1 的依据撑不起它：说的是试用期" in text and "C2" not in text
    assert kit.run.state.standing("C1") is Standing.HYPOTHESIS
    # 只提醒一次。再收尾就放行，但说清楚哪些不能当事实写
    text = await kit("finish", outcome="answered")
    assert "可以写回答了" in text and "C1 站不住" in text


async def test_broken_verifier_does_not_block_finishing():
    class Model:
        async def complete(self, *args):
            raise RuntimeError

    kit = Kit(new_run(verifier=ClaimVerifier(Model())))
    await kit("search", query="年假")
    await kit("note", **FACT)
    assert "可以写回答了" in await kit("finish", outcome="answered")


async def test_resume_goes_on_counting_and_may_be_repeated():
    kit = Kit()
    await kit("plan", constraints=["只看正式员工"], subgoals=["查清楚"])
    kit.run.enter_step(6, 0)
    kit.run.workspace.begin("刚才那件事接着弄")
    run = TaskRun(kit.run.workspace, TaskSettings(), None, max_steps=40, timeout_seconds=900)
    run.enter_step(1, 0)
    text = render_task(run)
    assert "用户在这之前说的，从早到晚：\n- 年假有几天\n" in text and "一直有效：\n- 只看正式员工" in text
    later = Kit(run)
    assert "已经接上之前的任务：年假有几天" in await later("plan", resume="unfinished")
    await later("plan", resume="unfinished", subgoals=[{"id": "S1", "status": "done"}])
    run.enter_step(2, 0)
    assert (run.state.steps, run.state.goal, run.state.followups) == (8, "年假有几天", ["刚才那件事接着弄"])
    assert run.stop_reason() is None
    with pytest.raises(ToolFailed, match="没有这个可以接着做的任务"):
        await Kit()("plan", resume="last")


def test_restart_keeps_counting_steps_and_tokens():
    run = new_run(max_steps=5, max_tokens=1000)
    run.enter_step(3, 600)
    run.restart()
    run.enter_step(1, 100)
    assert (run.state.steps, run.tokens, run.steps_left) == (4, 700, 1)
    run.enter_step(3, 500)
    assert run.stop_reason() == "steps"


async def test_model_always_sees_goal_evidence_and_warnings():
    kit = Kit(new_run(stall_warn=2, stall_stop=5))
    await kit("search", query="年假")
    await kit("plan", subgoals=["查天数", "查例外"])
    await kit("note", **FACT, closes="S1")
    kit.run.enter_step(4, 0)
    text = render_task(kit.run)
    for part in ("目标（用户原话）：年假有几天", "- S1 [完成] 查天数（见 C1）", "- C1 [有依据] 年假 10 天（依据 E1）",
                 "按意思检索", "最近 2 步认知没有推进"):
        assert part in text


# ---------------------------------------------------------------- 提醒
async def test_wandering_without_notes_is_not_progress():
    kit = Kit(new_run(stall_warn=2, stall_stop=4))
    for step in range(1, 9):
        kit.run.enter_step(step, 0)
        chunk = Chunk(f"n{step}", f"第 {step} 份", "kb", 1.0, doc_id=f"n{step}", doc_name=f"资料{'甲乙丙丁戊己庚辛'[step - 1]}.md", index=0)
        kit.space.found = Found((chunk,))
        if step == 4:
            assert any("已经查了 3 步还没有记录" in r for r in kit.run.reminders())
        await kit("search", query=f"第 {step} 次")
    # 前三步算进展，之后一直有新段落也不算
    assert kit.run.state.progressed_at == 3 and kit.run.stop_reason() == "stall"

    kit = Kit(new_run(stall_warn=2, stall_stop=4))
    for step in range(1, 9):
        kit.run.enter_step(step, 0)
        kit.run.record_result("query_order", "查订单", {"n": step}, f"第 {step} 个")
    assert kit.run.state.progressed_at == 8


def started(goal: str) -> TaskRun:
    workspace = Workspace()
    workspace.begin(goal)
    run = TaskRun(workspace, TaskSettings(), None, max_steps=40, timeout_seconds=900)
    run.enter_step(1, 0)
    return run


@pytest.mark.parametrize(("goal", "hint"), [
    ("年假有几天", False), ("总部的陶安要去潭州出差，住宿每晚最多能报多少元？", False),
    ("转正要什么材料？调薪流程是什么？", True), ("甲项目去 3 晚，乙项目去 5 晚，一共能报多少？对比一下", True),
])
def test_questions_with_several_parts_are_pointed_out_at_once(goal, hint):
    run = started(goal)
    assert any("不止一件事" in r for r in run.reminders()) is hint
    assert run.quiet is not hint
    run.plan(Plan.model_validate({"subgoals": [{"text": "一"}]}))
    assert not any("不止一件事" in r for r in run.reminders())


def test_versions_of_one_document_are_pointed_out():
    def named(*titles: str) -> list[Source]:
        return [Source(id=f"E{n}", kind="passage", title=title) for n, title in enumerate(titles)]

    assert versions(named("差旅办法（2024版）.md", "差旅办法（2026 版）.md", "人事制度.md")) == [["差旅办法（2024版）.md", "差旅办法（2026 版）.md"]]
    assert versions(named("报销指南v1.md", "报销指南 v2.1.pdf")) == [["报销指南v1.md", "报销指南 v2.1.pdf"]]
    assert versions(named("总部差旅标准.md", "物流差旅标准.md", "A1 手册.md", "A2 手册.md")) == []


# ---------------------------------------------------------------- 知识空间里的纯计算
def test_fusion_prefers_what_both_rankings_found():
    a, b, c = passages()
    assert [chunk.id for chunk in fuse([[a, b], [c, b]])] == ["c1", "c0", "c2"]


def test_documents_without_headings_still_have_an_outline():
    plain = [Chunk("x", "第一段  内容", "kb", 1.0, index=0), Chunk("y", "  ", "kb", 1.0, index=1)]
    assert [(s.index, s.title) for s in sections_of(plain)] == [(0, "第一段 内容")]
