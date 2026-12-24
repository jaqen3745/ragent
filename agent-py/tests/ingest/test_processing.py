"""数据通道：条件、每个加工项、出错时怎么办。"""

import json
from dataclasses import replace

import pytest

from ragent_agent.errors import AppError
from ragent_agent.llm.router import Completion, ModelCallError
from ragent_ingest import enrich
from ragent_ingest.chunking import Budget, chunk
from ragent_ingest.conditions import Condition, Facts
from ragent_ingest.enrich import DocumentNotes, Processor, attach
from ragent_ingest.parsers.blocks import CodeBlock, Heading, Paragraph, Picture, Table
from ragent_ingest.parsers.markdown import parse_markdown
from ragent_ingest.spec import Processing

FACTS = Facts("MARKDOWN", "退款说明.md", 2048, 500, 3)
BUDGET = Budget(max_chars=300, overlap_chars=0, rows_per_chunk=5)


class Model:
    """按任务类型回答；answers 里可以放文本、异常、函数。"""

    def __init__(self, **answers):
        self.answers = answers
        self.calls: list[tuple[str, str, str, str | None]] = []

    async def complete(self, messages, *, purpose, model_id=None):
        kind, system, user = purpose.removeprefix("ingest_"), messages[0]["content"], messages[1]["content"]
        self.calls.append((kind, system, user, model_id))
        answer = self.answers[kind]
        answer = answer(user) if callable(answer) else answer
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, Completion) else Completion(answer, False)


def processing(**steps) -> Processing:
    return Processing.model_validate({name: {"tasks": tasks} for name, tasks in steps.items()})


def rules(*items) -> Condition:
    return Condition.model_validate({"all": [dict(zip(("field", "operator", "value"), item, strict=True)) for item in items]})


# ------------------------------------------------------------------ 条件
@pytest.mark.parametrize(("rule", "met"), [
    (("fileType", "eq", "markdown"), True), (("fileType", "ne", "PDF"), True), (("fileName", "contains", "退款"), True),
    (("fileName", "not_contains", "退款"), False), (("fileSize", "gt", 2048), False), (("fileSize", "gte", "2048"), True),
    (("textLength", "lt", 500), False), (("textLength", "lte", 500.0), True), (("chunkCount", "eq", 3), True),
])
def test_each_comparison(rule, met):
    assert (rules(rule).unmet(FACTS) is None) == met


def test_all_rules_must_hold_and_the_failed_one_is_named():
    condition = rules(("fileType", "eq", "MARKDOWN"), ("chunkCount", "gt", 10))
    assert str(condition.unmet(FACTS)) == "分块数大于 10"
    assert str(rules(("fileSize", "lt", 1536)).unmet(FACTS)) == "文件大小小于 1.5 KB"
    assert rules().unmet(FACTS) is None


@pytest.mark.parametrize(("value", "message"), [
    ({"all": [{"field": "fileType", "operator": "gt", "value": "PDF"}]}, "文件类型不能用“大于”"),
    ({"all": [{"field": "fileSize", "operator": "gt", "value": "很大"}]}, "文件大小要填数字"),
    ({"all": [{"field": "fileName", "operator": "eq", "value": " "}]}, "不能为空"),
    ({"all": [{"field": "rawText", "operator": "eq", "value": "x"}]}, "fileType"),
    ("#ctx.chunks.size() > 3", "Condition"),
    ({"any": []}, "all"),
])
def test_bad_conditions_are_rejected(value, message):
    with pytest.raises(ValueError, match=message):
        Processing.model_validate({"enricher": {"tasks": [{"type": "summary"}], "condition": value}})


@pytest.mark.parametrize(("value", "message"), [
    ({"enhancer": {"tasks": [{"type": "questions"}]}}, "已经改到分块加工"),
    ({"enricher": {"tasks": [{"type": "context_enhance"}]}}, "分块加工不支持 context_enhance"),
    ({"enricher": {"tasks": [{"type": "summary"}, {"type": "summary"}]}}, "加了两次"),
    ({"enricher": {"tasks": []}}, "分块加工至少要选一项"),
    ({"allowedTypes": ["PDF", "EXE"]}, "不认识的文件类型 EXE"),
])
def test_bad_steps_are_rejected(value, message):
    with pytest.raises(ValueError, match=message):
        Processing.model_validate(value)


# ------------------------------------------------------------------ 全文加工
async def test_rewrite_replaces_text_but_never_touches_tables_images_and_code():
    fixed = [Table(["a"], [["1"]]), Picture("http://a/x.png", "image/png"), CodeBlock("py", "x = 1")]
    blocks = [Heading(1, "说明"), Paragraph("乱七八糟的第一段"), *fixed, Paragraph("乱七八糟的第二段")]
    model = Model(context_enhance=lambda text: "```markdown\n" + text.replace("乱七八糟", "整整齐齐") + "\n```")
    result, _, message = await Processor(model).enhance(blocks, processing(enhancer=[{"type": "context_enhance"}]).enhancer, {})
    assert result == [Heading(1, "说明"), Paragraph("整整齐齐的第一段"), *fixed, Paragraph("整整齐齐的第二段")]
    assert message == "整理了 2 段"
    assert not any("x = 1" in user or "http" in user for _, _, user, _ in model.calls)


@pytest.mark.parametrize("answer", [
    "太短", Completion("写到一半", True), ModelCallError("HTTP 500"), "",
], ids=["变短", "截断", "报错", "空"])
async def test_a_bad_rewrite_keeps_the_original(answer):
    good, bad = Paragraph("好的段落。" * 700), Paragraph("坏的段落。" * 700)
    model = Model(context_enhance=lambda text: answer if "坏" in text else text)
    result, _, message = await Processor(model).enhance(
        [good, bad], processing(enhancer=[{"type": "context_enhance"}]).enhancer, {})
    assert result == [good, bad] and "整理了 1 段，1 段保留原文" in message


async def test_long_documents_are_rewritten_in_pieces():
    document = "\n\n".join(f"## 第 {i} 节\n\n" + "这一节的内容。" * 100 for i in range(30))
    blocks = parse_markdown(document)
    model = Model(context_enhance=lambda text: text)
    result, _, _ = await Processor(model).enhance(blocks, processing(enhancer=[{"type": "context_enhance"}]).enhancer, {})
    assert result == blocks
    sizes = [len(user) for _, _, user, _ in model.calls]
    assert len(sizes) > 4 and max(sizes) <= 4000 and all(user.startswith("## 第") for _, _, user, _ in model.calls)


async def test_huge_documents_are_not_rewritten(monkeypatch):
    monkeypatch.setattr(enrich, "MAX_REWRITE_CHARS", 100)
    model, blocks = Model(), [Paragraph("字" * 200)]
    result, _, message = await Processor(model).enhance(blocks, processing(enhancer=[{"type": "context_enhance"}]).enhancer, {})
    assert result == blocks and "没有整理" in message and not model.calls


async def test_document_keywords_reach_every_chunk_but_not_its_content():
    model = Model(context_enhance=lambda text: text + "（已整理）", keywords='好的：["退款", "售后", "退款"]', metadata='{"source_file": "假的", "dept": "客服"}')
    tasks = [{"type": "metadata"}, {"type": "keywords"}, {"type": "context_enhance"}]
    blocks, notes, message = await Processor(model).enhance([Paragraph("正文。" * 400)], processing(enhancer=tasks).enhancer, {})
    assert notes == DocumentNotes(["退款", "售后"], {"source_file": "假的", "dept": "客服"})
    assert "关键词：退款、售后" in message
    # 关键词看的是整理后的内容
    assert all("（已整理）" in user for kind, _, user, _ in model.calls if kind != "context_enhance")
    chunks = chunk(blocks, BUDGET)
    attached = attach([replace(item, metadata={"source_file": "真的"}) for item in chunks], notes)
    assert len(attached) > 1
    for before, after in zip(chunks, attached, strict=True):
        assert after.content == before.content and after.embedding_text == before.embedding_text + "\n文档关键词：退款、售后"
        assert after.metadata == {"source_file": "真的", "dept": "客服"}


# ------------------------------------------------------------------ 分块加工
async def test_chunk_results_go_into_the_vector_text_and_metadata():
    model = Model(keywords='["退款"]', summary="讲退款", questions='["多久到账？", "怎么退？"]', metadata='{"days": 3}')
    tasks = [{"type": kind} for kind in ("keywords", "summary", "questions", "metadata")]
    chunks = chunk([Heading(1, "规则"), Paragraph("三天到账。")], BUDGET)
    [result], message, sample = await Processor(model).enrich(chunks, processing(enricher=tasks).enricher, {})
    assert result.content == chunks[0].content
    assert result.embedding_text == chunks[0].embedding_text + "\n关键词：退款\n摘要：讲退款\n问题：多久到账？ 怎么退？"
    assert result.metadata == {"days": 3, "keywords": ["退款"], "summary": "讲退款", "questions": ["多久到账？", "怎么退？"]}
    assert message == "给 1 块加了关键词、摘要、问题、元数据" and sample["summary"] == "讲退款"


async def test_some_failures_are_skipped_and_counted_all_failures_fail_the_step():
    chunks = chunk([Paragraph(f"第 {i} 段。" + "字" * 280) for i in range(4)], BUDGET)
    model = Model(keywords=lambda text: "我不会" if "第 1" in text else ModelCallError("HTTP 500") if "第 2" in text else '["词"]')
    enricher = processing(enricher=[{"type": "keywords"}]).enricher
    results, message, _ = await Processor(model).enrich(chunks, enricher, {})
    assert ["关键词" in item.embedding_text for item in results] == [True, False, False, True]
    assert "2 次加工失败已跳过" in message
    with pytest.raises(AppError, match="全部失败：HTTP 500"):
        await Processor(Model(keywords=ModelCallError("HTTP 500"))).enrich(chunks, enricher, {})


async def test_custom_prompts_and_model():
    model = Model(summary="好")
    enricher = Processing.model_validate({"enricher": {"modelId": "qwen", "tasks": [
        {"type": "summary", "systemPrompt": "你是编辑", "userPromptTemplate": "{{fileName}} 第 {{chunkIndex}} 块：{{text}}"},
    ]}}).enricher
    await Processor(model).enrich(chunk([Paragraph("正文 {{fileName}}")], BUDGET), enricher, {"fileName": "a.md"})
    assert model.calls == [("summary", "你是编辑", "a.md 第 0 块：正文 {{fileName}}", "qwen")]


def test_spec_from_java_json():
    value = {"allowedTypes": ["PDF"], "enhancer": {"modelId": " ", "tasks": [{"type": "keywords", "systemPrompt": None}],
                                                  "condition": {"all": []}}}
    parsed = Processing.model_validate_json(json.dumps(value))
    assert parsed.enhancer.model_id is None and parsed.model_ids == set() and parsed.enricher is None
