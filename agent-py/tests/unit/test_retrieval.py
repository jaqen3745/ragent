import json
import re
import time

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

    async def embed(self, text, model_id):
        return [3.0, 4.0]

    async def rerank(self, *args):
        raise RuntimeError("精排挂了")


# ---------------------------------------------------------------- 改写
@pytest.mark.parametrize(("text", "mapping", "expected"), [
    # 精确：出现就替换，已经是目标词的不动
    ("年休和年休假", ("年休", "年休假", 1), "年休假和年休假"),
    ("开票和开发票", ("票", "发票", 1), "开发票和开发票"),
    ("1+1 等于 11", ("1+1", r"\1", 1), r"\1 等于 11"),
    # 前缀：只管开头那一段
    ("专票怎么开专票", ("专票", "增值税专用发票", 2), "增值税专用发票怎么开专票"),
    ("怎么开专票", ("专票", "增值税专用发票", 2), "怎么开专票"),
    ("年休假几天", ("年休", "年休假", 2), "年休假几天"),
    # 正则：目标词原样填入
    ("苹果 耳机和苹果耳机", (r"苹果\s*耳机", "AirPods", 3), "AirPods和AirPods"),
    ("年休、年休假", ("年休|年假", "年休假", 3), "年休假、年休假"),
    ("a1b22", (r"(\d)\d?", r"\1", 3), r"a\1b\1"),
    ("abc", ("x*", "y", 3), "abc"),
    # 整词：挨着汉字算独立的词，挨着字母数字不算
    ("用AI写，AIR 和 OpenAI、AI_2 不算", ("AI", "人工智能", 4), "用人工智能写，AIR 和 OpenAI、AI_2 不算"),
])
def test_term_mapping(text, mapping, expected):
    assert normalize_terms(text, [mapping]) == expected


def test_term_mappings_apply_in_order_and_skip_broken_ones(caplog):
    text = "专票" + "a" * 40
    mappings = [("(专", "坏", 3), ("(a|aa)+b", "慢", 3), ("专票", "普票", 1), ("普票", "发票", 1)]
    started = time.perf_counter()
    assert normalize_terms(text, mappings) == "发票" + "a" * 40
    assert time.perf_counter() - started < 0.5
    assert [record.args[0] for record in caplog.records] == ["(专", "(a|aa)+b"]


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
        return {"a": "m", "b": "m"}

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


# ---------------------------------------------------------------- 每个库用自己的向量模型
class MixedRepository(Repository):
    """a、c 用 m1，b 用 m2。向量对不上模型就查不到。"""

    async def active_collections(self):
        return {"a": "m1", "b": "m2", "c": "m1"}

    async def search_vectors(self, vector, collections, limit):
        assert vector == ([1.0, 0.0] if set(collections) <= {"a", "c"} else [0.0, 1.0])
        # m2 的分数整体偏低，不代表更不相关
        base = 0.8 if collections[0] == "a" else 0.3
        return [Chunk(f"{collections[0]}{i}", "t", collections[0], base - i / 100) for i in range(limit)]


class MixedRouter(Router):
    def __init__(self, broken: str = ""):
        super().__init__()
        self.broken = broken
        self.calls = []

    async def embed(self, text, model_id):
        self.calls.append(model_id)
        if model_id == self.broken:
            raise RuntimeError("模型挂了")
        return {"m1": [2.0, 0.0], "m2": [0.0, 5.0]}[model_id]


async def recalled(router: Router, question: SubQuestion) -> list[str]:
    """送去精排的候选。"""
    engine = RetrievalEngine(MixedRepository(), router, SETTINGS)
    active = await MixedRepository().active_collections()
    scope = resolve_scope(question, list(active), SETTINGS)
    return [chunk.id for chunk in await engine._recall("q", scope, active)]


async def test_each_collection_is_searched_with_its_own_model():
    router = MixedRouter()
    found = await recalled(router, sub())
    assert sorted(router.calls) == ["m1", "m2"]
    # 总数不变，两个模型各占一半，不因为分数偏低就被挤掉
    assert sorted(found) == sorted([f"a{i}" for i in range(10)] + [f"b{i}" for i in range(10)])


async def test_targeted_and_supplement_quotas_hold_across_models():
    router = MixedRouter()
    found = await recalled(router, sub((node("x", "b"), 0.9)))
    assert sorted(router.calls) == ["m1", "m2"]
    assert sum(i.startswith("b") for i in found) == 15 and len(found) == 20


async def test_broken_model_only_loses_its_own_collections():
    assert {i[0] for i in await recalled(MixedRouter(broken="m2"), sub())} == {"a"}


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
def configured(**search) -> RetrievalSettings:
    return RetrievalSettings.from_config(load_settings(env={"SPRING_APPLICATION_JSON": json.dumps({"rag": {"search": search}})}))


@pytest.mark.parametrize(("search", "message"), [
    ({"default-top-k": 0}, "最终条数 0"),
    ({"recall-budget": 5}, "召回条数 5"),
    ({"fusion": {"rerank-candidate-limit": 9}}, "精排候选上限 9"),
    ({"scope": {"min-intent-score": 0.3}}, "意图最低分 0.3"),
    ({"scope": {"confidence-threshold": 0.4}}, "置信阈值 0.4"),
    ({"scope": {"confidence-threshold": 1.5}}, "置信阈值 1.5"),
    ({"scope": {"supplement-ratio": 1}}, "补充比例 1.0"),
    ({"evidence": {"min-rerank-score": 1.5}}, "精排最低分 1.5"),
    ({"scope": {"min-intent-score": "nan"}}, "意图最低分 nan"),
    ({"scope": {"confidence-threshold": "nan"}}, "置信阈值 nan"),
    ({"scope": {"supplement-ratio": "nan"}}, "补充比例 nan"),
    ({"evidence": {"min-rerank-score": "nan"}}, "精排最低分 nan"),
])
def test_wrong_settings_fail_at_startup(search, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        configured(**search)


def test_evidence_gate_needs_rerank():
    with pytest.raises(ValueError, match="证据闸门"):
        RetrievalSettings.from_config(load_settings(env={"RAG_RERANK_ENABLED": "false"}))


def test_limits_themselves_and_switched_off_values_are_allowed():
    assert configured(**{"recall-budget": 0}).recall_budget == 10
    configured(**{"recall-budget": 10}, fusion={"rerank-candidate-limit": 10})
    configured(fusion={"rerank-candidate-limit": 0}, evidence={"min-rerank-score": 0},
               scope={"min-intent-score": 0.35, "confidence-threshold": 1, "supplement-ratio": 0})
    configured(evidence={"min-rerank-score": 1})
