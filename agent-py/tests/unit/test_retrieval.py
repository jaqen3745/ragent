from pathlib import Path

import pytest

from ragent_agent.config import load_settings
from ragent_agent.retrieval import guidance
from ragent_agent.retrieval.engine import RetrievalEngine, eligible_intents, resolve_scope, split_quota
from ragent_agent.retrieval.intent import classify_all
from ragent_agent.retrieval.render import render_evidence
from ragent_agent.retrieval.rewrite import Rewritten, normalize_terms, rewrite, split_by_rule
from ragent_agent.retrieval.settings import RetrievalSettings
from ragent_agent.retrieval.types import Chunk, IntentNode, Scope, ScoredIntent, SubQuestion

SETTINGS = RetrievalSettings.from_config(load_settings(env={}))
PROMPTS = Path(__file__).parents[2] / "src/ragent_agent/prompts"
JAVA_PROMPTS = Path(__file__).parents[3] / "rag/src/main/resources/prompt"


def node(node_id: str, *collections: str, name: str = "", parent: str | None = None, top_k=None) -> IntentNode:
    return IntentNode(node_id, name or node_id, parent, name or node_id, collections=collections, top_k=top_k)


def sub(*intents: tuple[IntentNode, float]) -> SubQuestion:
    return SubQuestion("q", tuple(ScoredIntent(n, s) for n, s in intents))


class Router:
    """按次序给出回复；给的是异常就抛出。"""

    def __init__(self, *replies):
        self.replies = list(replies)

    async def chat(self, *args, **kwargs):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def embed(self, text):
        return [3.0, 4.0]

    async def rerank(self, *args):
        raise RuntimeError("精排挂了")


# ---------------------------------------------------------------- 改写
def test_term_mapping_skips_text_already_normalized():
    assert normalize_terms("年休和年休假", [("年休", "年休假")]) == "年休假和年休假"


@pytest.mark.parametrize("reply", [RuntimeError(), "不是 JSON", "[]", '{"rewrite":" "}'])
async def test_rewrite_falls_back_to_question(reply):
    assert await rewrite(Router(reply), "原问题") == Rewritten("原问题", ("原问题",))


async def test_rewrite_accepts_fenced_json():
    reply = '```json\n{"rewrite":"改写","sub_questions":["一"," ",3]}\n```'
    assert await rewrite(Router(reply), "原问题") == Rewritten("改写", ("一",))


def test_split_by_rule():
    assert split_by_rule("年假几天？工资呢").sub_questions == ("年假几天？", "工资呢？")


# ---------------------------------------------------------------- 意图和歧义
@pytest.mark.parametrize("reply", [RuntimeError(), "乱码", '{"other":1}'])
async def test_intent_failure_means_no_intent(reply):
    assert await classify_all(Router(reply), ["q"], [node("a", "kb")]) == [SubQuestion("q")]


async def test_intent_keeps_best_score_of_known_nodes():
    reply = '{"results":[{"id":"a","score":0.3},{"id":"x","score":1},{"id":"b","score":0.5},{"id":"a","score":0.8}]}'
    [result] = await classify_all(Router(reply), ["q"], [node("a"), node("b")])
    assert [(s.node.id, s.score) for s in result.intents] == [("a", 0.8), ("b", 0.5)]


async def test_guidance_only_for_same_named_nodes():
    nodes = {n.id: n for n in (node("oa", name="OA系统"), node("ins", name="保险"),
                               node("oa-s", name="数据安全", parent="oa"), node("ins-s", name="数据安全", parent="ins"),
                               node("it", name="IT支持"))}
    same = [sub((nodes["oa-s"], 0.6), (nodes["ins-s"], 0.6))]
    different = [sub((nodes["oa-s"], 0.6), (nodes["it"], 0.6))]
    yes = '{"ambiguous":true}'
    assert "数据安全" in await guidance.detect_ambiguity(Router(yes), "数据安全", same, nodes, 6)
    assert await guidance.detect_ambiguity(Router('{"ambiguous":false}'), "数据安全", same, nodes, 6) is None
    assert await guidance.detect_ambiguity(Router(RuntimeError()), "数据安全", same, nodes, 6) is None
    # 名字不同就不必问模型
    assert await guidance.detect_ambiguity(Router(), "数据安全", different, nodes, 6) is None


# ---------------------------------------------------------------- 范围
def test_scope_narrows_only_with_confident_and_active_collections():
    active = ["a", "b", "c"]
    assert resolve_scope(sub((node("x", "b", "gone"), 0.9)), active, SETTINGS) == Scope(
        True, ("b",), ("a", "c"), (ScoredIntent(node("x", "b", "gone"), 0.9),)
    )
    everything = Scope(False, ("a", "b", "c"))
    assert resolve_scope(sub((node("x", "b"), 0.59)), active, SETTINGS) == everything
    assert resolve_scope(sub((node("x", "gone"), 0.9)), active, SETTINGS) == everything
    assert resolve_scope(sub((node("x"), 0.9)), active, SETTINGS) == everything


def test_quota_keeps_room_for_targeted_collections():
    def quota(top_k):
        return split_quota(Scope(True, ("a",), ("b",), (ScoredIntent(node("x", "a", top_k=top_k), 1),)), SETTINGS)

    assert quota(None) == (15, 5)
    assert quota(1) == (1, 0)
    assert quota(2) == (1, 1)
    # 四舍五入，不是取偶
    assert quota(10) == (7, 3)
    assert quota(100) == (30, 10)


def test_rules_apply_only_when_the_intent_has_evidence():
    question = sub((node("x", "a"), 0.9), (node("weak", "z"), 0.36))
    scope = Scope(True, ("a",), ("b",), question.intents[:1])
    chunk = Chunk("1", "t", "b", 1.0)
    assert eligible_intents(question, scope, [chunk]) == {"weak"}
    assert eligible_intents(question, scope, []) == frozenset()


# ---------------------------------------------------------------- 降级
class Repository:
    def __init__(self, fail_on: str = ""):
        self.fail_on = fail_on

    async def active_collections(self):
        return ["a", "b"]

    async def search_vectors(self, vector, collections, limit):
        assert vector == [0.6, 0.8]
        if self.fail_on in collections:
            raise RuntimeError("查询失败")
        return [Chunk(f"{collections[0]}{i}", "t", collections[0], i / 100) for i in range(limit)]

    async def chunk_metadata(self, ids):
        raise RuntimeError("查询失败")


async def test_supplement_failure_keeps_targeted_results():
    engine = RetrievalEngine(Repository(fail_on="b"), Router(), SETTINGS)
    [evidence] = await engine.retrieve([sub((node("x", "a"), 0.9))])
    # 补元数据和精排也都失败了，各自跳过，仍然按向量分返回前 10 条
    assert [c.id for c in evidence.chunks] == [f"a{i}" for i in range(14, 4, -1)]


async def test_recall_failure_means_empty_evidence():
    [evidence] = await RetrievalEngine(Repository(fail_on="a"), Router(), SETTINGS).retrieve([sub()])
    assert evidence.chunks == ()


# ---------------------------------------------------------------- 渲染
def test_render_orders_marks_gaps_and_drops_duplicates():
    def chunk(i, index, text, doc="d1"):
        return Chunk(i, text, "a", 1.0, doc_id=doc, doc_name="<手册>.md", index=index)

    text = render_evidence(
        [chunk("3", 3, " 丙 "), chunk("9", 0, "另一篇", "d2"), chunk("1", 0, "甲"), chunk("2", 1, "乙"), chunk("1", 0, "甲")],
        ["规则"], include_doc_name=True,
    )
    assert text == (
        "<retrieval>\n<rules>\n规则\n</rules>\n"
        "<document>\n<doc_name>手册.md</doc_name>\n甲\n乙\n……\n丙\n</document>\n"
        "<document>\n<doc_name>手册.md</doc_name>\n另一篇\n</document>\n"
        "</retrieval>"
    )


# ---------------------------------------------------------------- 配置
@pytest.mark.parametrize("override", [
    '{"rag":{"search":{"channels":{"keyword":{"enabled":true}}}}}',
    '{"rag":{"vector":{"type":"milvus"}}}',
    '{"rag":{"intent":{"type":"jev"}}}',
    '{"rag":{"rerank":{"enabled":false}}}',
    '{"rag":{"search":{"recall-budget":5}}}',
])
def test_unsupported_settings_fail_at_startup(override):
    with pytest.raises(ValueError):
        RetrievalSettings.from_config(load_settings(env={"SPRING_APPLICATION_JSON": override}))


def test_shared_prompts_match_java():
    """检索的提示词 Workflow 和 /rag/eval 还在用，两边要一致。"""
    shared = {p.name for p in PROMPTS.glob("*.st")} & {p.name for p in JAVA_PROMPTS.glob("*.st")}
    assert {"user-question-rewrite.st", "intent-classifier.st"} <= shared
    for name in shared:
        assert (PROMPTS / name).read_text("utf-8") == (JAVA_PROMPTS / name).read_text("utf-8"), name
