import json
import re
import time
from datetime import date

import pytest

from ragent_agent.config import load_settings
from ragent_agent.knowledge.repository import Base, Document
from ragent_agent.knowledge.space import KnowledgeSpace, Range, SearchFailed
from ragent_agent.llm.router import RerankHit
from ragent_agent.retrieval.engine import RetrievalEngine
from ragent_agent.retrieval.render import render_evidence
from ragent_agent.retrieval.settings import RetrievalSettings
from ragent_agent.retrieval.terms import normalize_terms
from ragent_agent.retrieval.types import Chunk, IntentNode

SETTINGS = RetrievalSettings.from_config(load_settings(env={}))
# ---------------------------------------------------------------- 术语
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


# ---------------------------------------------------------------- 检索
class Retrieval:
    """a、c 用 m1，b 用 m2。向量对不上模型就查不到。"""

    def __init__(self, fail: str = ""):
        self.fail = fail

    async def term_mappings(self):
        return [("年休", "年休假", 1)]

    async def intent_leaves(self, kind):
        return [IntentNode("1", "人事", None, "集团 > 人事", "考勤和请假", ("a",), " 写明天数 "),
                IntentNode("2", "保险", None, "集团 > 保险", None, ("b",), "写明险种"),
                IntentNode("3", "杂项", None, "杂项", None, ("a",))]

    async def active_collections(self):
        return {"a": "m1", "b": "m2", "c": "m1"}

    async def search_vectors(self, vector, collections, limit):
        if self.fail == "vectors":
            raise RuntimeError("查询失败")
        assert vector == ([1.0, 0.0] if set(collections) <= {"a", "c"} else [0.0, 1.0])
        # m2 的分数整体偏低，不代表更不相关
        base = 0.8 if collections[0] == "a" else 0.3
        return [Chunk(f"{collections[0]}{i}", "t", collections[0], base - i / 100) for i in range(limit)]

    async def chunk_metadata(self, ids):
        if self.fail == "metadata":
            raise RuntimeError("查询失败")
        return {i: (f"doc-{i}", 0, f"{i}.md", date(2026, 3, 1)) for i in ids}


class Knowledge:
    def __init__(self, hits: dict[str, float] | None = None, fail: bool = False):
        self.hits, self.fail, self.words = hits or {}, fail, None

    async def search_words(self, words, collections, doc_ids, limit):
        self.words = words
        if self.fail:
            raise RuntimeError("超时")
        return [Chunk(i, "t", "a", score) for i, score in self.hits.items()][:limit]

    async def bases(self):
        return [Base("甲", "a", 2), Base("丙", "c", 1)]

    async def documents_named(self, names):
        assert names == ["城市目录", "差旅办法"]
        return [Document("doc-a0", "差旅办法.md", "甲", 1), Document("d9", "城市目录（2026版）.md", "甲", 1)]


class Router:
    """scores 是精排给每个候选的分数，按候选顺序。"""

    def __init__(self, broken: str = "", scores: dict[int, float] | None = None):
        self.broken, self.scores, self.asked = broken, scores, []
        self.candidates = 0

    async def embed(self, text, model_id):
        self.asked.append((model_id, text))
        if self.broken in (model_id, "all"):
            raise RuntimeError("模型挂了")
        return {"m1": [2.0, 0.0], "m2": [0.0, 5.0]}[model_id]

    async def rerank(self, question, documents, limit):
        self.candidates = len(documents)
        if self.scores is None:
            raise RuntimeError("精排挂了")
        ranked = sorted(range(len(documents)), key=lambda i: -self.scores.get(i, 0.0))
        return [RerankHit(i, self.scores.get(i, 0.0)) for i in ranked[:limit]]


def space(router: Router | None = None, retrieval: Retrieval | None = None, knowledge: Knowledge | None = None):
    router, retrieval = router or Router(scores={0: 0.9}), retrieval or Retrieval()
    return KnowledgeSpace(knowledge or Knowledge(), retrieval, RetrievalEngine(retrieval, router, SETTINGS), router, SETTINGS)


async def test_query_is_used_as_written_apart_from_terms():
    router = Router(scores={0: 0.9})
    found = await space(router).search("  年休几天 ")
    assert sorted(router.asked) == [("m1", "年休假几天"), ("m2", "年休假几天")]
    assert len(found.chunks) == SETTINGS.top_k == 5 and found.complete
    assert (found.chunks[0].doc_name, found.chunks[0].updated) == ("a0.md", date(2026, 3, 1))
    assert len((await space().search("年休", limit=12)).chunks) == 12


async def test_terms_are_not_swapped_in_keywords():
    router, knowledge = Router(scores={0: 0.9}), Knowledge()
    await space(router, knowledge=knowledge).search("年休几天", ["年休"])
    # 按意思查的换成资料里的说法，关键词照原样找
    assert {text for _, text in router.asked} == {"年休假几天"} and knowledge.words == ["年休"]


async def test_each_collection_is_searched_with_its_own_model():
    router = Router(scores={0: 0.9})
    found = (await space(router).search("q", limit=20)).chunks
    # 两个模型轮流取，不因为分数偏低就被挤掉
    assert router.candidates == 40
    assert {chunk.id[0] for chunk in found} == {"a", "b"}


async def test_meaning_and_words_are_merged():
    knowledge = Knowledge({"w1": 1.0, "a3": 0.5})
    found = await space(Router(), knowledge=knowledge).search("q", ["HT-27", " ht-27 ", "潭州"])
    assert knowledge.words == ["ht-27", "潭州"]
    # 两路都有的排在最前。精排挂了，按名次合并的结果用
    assert found.chunks[0].id == "a3" and "w1" in [chunk.id for chunk in found.chunks]


async def test_best_word_matches_are_never_crowded_out():
    crowded = Router(scores=dict.fromkeys(range(40), 0.9))
    found = await space(crowded, knowledge=Knowledge({"w1": 0.5, "w2": 0.5, "w3": 0.5})).search("q", ["甲", "乙"])
    assert len(found.chunks) == 5 and {"w1", "w2"} <= {chunk.id for chunk in found.chunks}


async def test_words_alone_need_no_model():
    router = Router(broken="all")
    found = await space(router, knowledge=Knowledge({"w1": 1.0, "w2": 0.5})).search(keywords=["潭州"])
    assert [chunk.id for chunk in found.chunks] == ["w1", "w2"] and router.asked == []


async def test_broken_model_only_loses_its_own_collections_and_says_so():
    found = await space(Router(broken="m2", scores={0: 0.9})).search("q")
    assert {chunk.id[0] for chunk in found.chunks} == {"a"} and not found.complete


async def test_failing_to_look_is_not_the_same_as_finding_nothing():
    with pytest.raises(SearchFailed):
        await space(Router(broken="all")).search("q")
    with pytest.raises(SearchFailed):
        await space(retrieval=Retrieval("vectors")).search("q", ["词"])
    with pytest.raises(SearchFailed):
        await space(knowledge=Knowledge(fail=True)).search(keywords=["词"])
    # 都查成了，确实没有
    nothing = await space().search(keywords=["词"])
    assert nothing.chunks == nothing.nearest == () and nothing.complete


async def test_weak_matches_are_only_named():
    weak = Router(scores={0: 0.1, 1: 0.05})
    found = await space(weak).search("q")
    assert found.chunks == () and [chunk.id for chunk in found.nearest] == ["a0", "b0", "a1"] and found.rules == ()
    # 给的词都真的出现过，就不因为意思不够像而丢掉
    found = await space(weak, knowledge=Knowledge({"w1": 1.0, "w2": 0.5})).search("q", ["甲", "乙"])
    assert [chunk.id for chunk in found.chunks] == ["w1"] and found.weak
    # 意思上够相关的不带这个记号
    assert not (await space(knowledge=Knowledge({"w1": 1.0})).search("q", ["甲"])).weak


async def test_missing_metadata_is_not_fatal():
    assert (await space(retrieval=Retrieval("metadata")).search("q")).chunks[0].doc_name is None


async def test_intent_tree_gives_rules_and_topics():
    assert (await space().search("q")).rules == ("[集团 > 人事] 写明天数", "[集团 > 保险] 写明险种")
    assert (await space(knowledge=Knowledge({"w": 1.0})).search(keywords=["词"])).rules == ("[集团 > 人事] 写明天数",)
    assert [base.topics for base in await space().bases()] == [("人事（考勤和请假）", "杂项"), ()]


async def test_range_limits_the_collections():
    router = Router(scores={0: 0.9})
    await space(router).search("q", within=Range(collections=("b",)))
    assert [model for model, _ in router.asked] == ["m2"]


async def test_mentioned_documents_leave_out_the_ones_already_seen():
    chunk = Chunk("a0", "见《城市目录》和《差旅办法》。《》不算", "a", 1.0, doc_id="doc-a0")
    assert [d.id for d in await space().mentioned([chunk])] == ["d9"]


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
    ({"recall-budget": 4}, "召回条数 4"),
    ({"fusion": {"rerank-candidate-limit": 4}}, "精排候选上限 4"),
    ({"evidence": {"min-rerank-score": 1.5}}, "精排最低分 1.5"),
    ({"evidence": {"min-rerank-score": "nan"}}, "精排最低分 nan"),
])
def test_wrong_settings_fail_at_startup(search, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        configured(**search)


def test_evidence_gate_needs_rerank():
    with pytest.raises(ValueError, match="精排分"):
        RetrievalSettings.from_config(load_settings(env={"RAG_RERANK_ENABLED": "false"}))


def test_limits_themselves_and_switched_off_values_are_allowed():
    assert configured(**{"recall-budget": 0}).recall_budget == 5
    configured(**{"recall-budget": 5}, fusion={"rerank-candidate-limit": 5})
    configured(fusion={"rerank-candidate-limit": 0}, evidence={"min-rerank-score": 0})
    configured(evidence={"min-rerank-score": 1})
