"""从 Java 接口走完整的入库流程，查数据库核对。要先起好 Java、入库服务和假模型，见 README。"""

import asyncio
import json
import os
import uuid

import httpx
import psycopg
import pytest

from ragent_agent.config import load_settings
from tests.ingest.baseline import FILES, FIXTURES
from tests.ingest.conftest import FAKES
from tests.support.ingest_models import FAIL

pytestmark = pytest.mark.skipif(not os.environ.get("RAGENT_INGEST_JAVA_URL"), reason="没有设置 RAGENT_INGEST_JAVA_URL")


async def test_ingest_and_ingest_again(kb):
    doc = await kb.upload("merchant-manual.md", (FIXTURES / "documents/merchant-manual.md").read_bytes())
    assert await kb.chunk(doc) == "success"
    first = await kb.chunks(doc)
    status, count, error, steps = await kb.last_log(doc)
    assert (status, count, error) == ("success", len(first), None)
    assert [step["name"] for step in steps] == ["parse", "chunk", "embed", "persist"]
    [log] = (await kb.call("GET", f"/knowledge-base/docs/{doc}/chunk-logs"))["records"]
    assert log["otherDuration"] == max(0, log["totalDuration"] - sum(step["durationMs"] for step in steps))
    await kb.check_vectors(doc)
    # 换参数重新分块，旧的要全部换掉
    await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={
        "docName": "merchant-manual.md", "processMode": "chunk", "ingestionSpec": json.dumps({"maxChars": 300, "overlapChars": 40}),
    })
    assert await kb.chunk(doc) == "success"
    second = await kb.chunks(doc)
    assert len(second) > len(first) and not {item[0] for item in first} & {item[0] for item in second}
    await kb.check_vectors(doc)
    # 旧的是真删掉，不是打个标记留在表里
    count = "SELECT count(*) FROM t_knowledge_chunk WHERE doc_id = %s"
    assert await kb.rows(count, doc) == [(len(second),)]
    await kb.call("DELETE", f"/knowledge-base/docs/{doc}")
    assert await kb.rows(count, doc) == [(0,)]


async def test_images_can_be_opened(kb):
    doc = await kb.upload("office.docx", (FILES / "office.docx").read_bytes())
    assert await kb.chunk(doc) == "success"
    [[content, metadata]] = await kb.rows("SELECT content, metadata FROM t_knowledge_vector WHERE metadata->>'doc_id' = %s", doc)
    urls = [asset["url"] for asset in metadata["assets"] if asset["url"].startswith("http://")]
    assert len(urls) >= 3
    async with httpx.AsyncClient() as client:
        for url in urls:
            if "example.com" not in url:
                assert url in content
                response = await client.get(url)
                assert response.status_code == 200 and response.headers["content-type"].startswith("image/")


async def image_urls(kb, doc: str) -> set[str]:
    rows = await kb.rows("SELECT metadata FROM t_knowledge_vector WHERE metadata->>'doc_id' = %s", doc)
    return {asset["url"] for [metadata] in rows for asset in metadata["assets"] if f"/{doc}/" in asset["url"]}


async def statuses(urls: set[str]) -> set[int]:
    async with httpx.AsyncClient() as client:
        return {(await client.get(url)).status_code for url in urls}


async def test_images_go_away_with_their_document(kb):
    doc = await kb.remote("office.docx")
    assert await kb.chunk(doc) == "success"
    first = await image_urls(kb, doc)
    assert len(first) == 2 and await statuses(first) == {200}
    # 图片没变，重新分块后地址也不变，以前的聊天记录里照样能打开
    assert await kb.chunk(doc) == "success"
    assert await image_urls(kb, doc) == first and await statuses(first) == {200}
    # 分块失败，旧分块还在用旧图片
    await kb.fake(pages={"bad.md": f"# 坏的\n\n{FAIL}"})
    await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={"docName": "图", "sourceLocation": f"{FAKES}/remote/bad.md"})
    await kb.call("POST", f"/knowledge-base/docs/{doc}/chunk")
    await kb.failed_log(doc)
    assert await image_urls(kb, doc) == first and await statuses(first) == {200}
    await kb.db.execute("DELETE FROM t_knowledge_task WHERE biz_id = %s", (doc,))
    await kb.db.execute("UPDATE t_knowledge_document SET status = 'failed' WHERE id = %s", (doc,))
    # 换成别的图片，旧的就打不开了
    await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={"docName": "图", "sourceLocation": f"{FAKES}/remote/photo.png"})
    assert await kb.chunk(doc) == "success"
    second = await image_urls(kb, doc)
    assert len(second) == 1 and await statuses(second) == {200} and await statuses(first - second) == {404}
    await kb.call("DELETE", f"/knowledge-base/docs/{doc}")
    assert await statuses(first | second) == {404}


async def test_editing_chunks_keeps_vectors_in_step(kb):
    doc = await kb.upload("a.md", "# 规则\n\n" + "退款需要三个工作日到账。" * 60, {"maxChars": 200, "overlapChars": 20, "toleranceFactor": 1})
    await kb.chunk(doc)
    ids = [item[0] for item in await kb.chunks(doc)]
    path = f"/knowledge-base/docs/{doc}/chunks"
    await kb.call("PUT", f"{path}/{ids[0]}", json={"content": "改过的正文"})
    created = await kb.call("POST", path, json={"content": "手工新增的分块"})
    chunks = await kb.chunks(doc)
    assert chunks[0][1:3] == ("改过的正文", "改过的正文") and chunks[-1][0] == created["id"]
    await kb.check_vectors(doc)
    # 停用一个，再改它：不能让停用的内容被检索到
    await kb.call("PATCH", f"{path}/{ids[1]}/enable", params={"value": "false"})
    await kb.call("PUT", f"{path}/{ids[1]}", json={"content": "停用时改的"})
    await kb.check_vectors(doc)
    await kb.call("PATCH", f"{path}/{ids[1]}/enable", params={"value": "true"})
    await kb.call("PATCH", f"{path}/batch-enable", params={"value": "false"}, json={"chunkIds": ids[:3]})
    await kb.check_vectors(doc)
    await kb.call("PATCH", f"{path}/batch-enable", params={"value": "true"}, json={"chunkIds": ids[:3]})
    await kb.call("DELETE", f"{path}/{ids[2]}")
    await kb.check_vectors(doc)
    [[count]] = await kb.rows("SELECT chunk_count FROM t_knowledge_document WHERE id = %s", doc)
    assert count == len(ids)


async def test_disabling_a_document_removes_its_vectors(kb):
    doc = await kb.upload("excel.xlsx", (FILES / "excel-large.xlsx").read_bytes())
    await kb.chunk(doc)
    before = await kb.vectors(doc)
    await kb.call("PATCH", f"/knowledge-base/docs/{doc}/enable", params={"value": "false"})
    assert await kb.vectors(doc) == {}
    await kb.call("PATCH", f"/knowledge-base/docs/{doc}/enable", params={"value": "true"})
    # 表格的向量文本和正文不同，重新算出来的要和入库时一样
    assert await kb.vectors(doc) == before
    await kb.call("DELETE", f"/knowledge-base/docs/{doc}")
    assert await kb.vectors(doc) == {} and await kb.chunks(doc) == []


async def test_a_failed_edit_changes_nothing(kb):
    doc = await kb.upload("a.md", "# 标题\n\n正文")
    await kb.chunk(doc)
    before = await kb.chunks(doc)
    path = f"/knowledge-base/docs/{doc}/chunks"
    with pytest.raises(AssertionError, match="向量化失败"):
        await kb.call("PUT", f"{path}/{before[0][0]}", json={"content": f"新内容{FAIL}"})
    with pytest.raises(AssertionError, match="向量化失败"):
        await kb.call("POST", path, json={"content": f"新增{FAIL}"})
    assert await kb.chunks(doc) == before
    await kb.check_vectors(doc)


async def test_bad_files_fail_once_with_a_reason(kb):
    good = await kb.upload("a.xlsx", (FILES / "excel-large.xlsx").read_bytes())
    await kb.chunk(good)
    bad = await kb.upload("broken.xlsx", (FILES / "broken.xlsx").read_bytes())
    # 不重试，所以很快就有结果
    assert await kb.chunk(bad, 5) == "failed"
    status, _, error, _ = await kb.last_log(bad)
    assert status == "failed" and "打不开" in error


async def test_model_trouble_is_retried(kb):
    doc = await kb.upload("a.md", "# 标题\n\n正文")
    # 入库服务自己会试 4 次，第一轮全部失败，10 秒后任务表再来一轮
    await kb.fake(failures=4)
    assert await kb.chunk(doc, 60) == "success"
    logs = await kb.rows("SELECT status, error_message FROM t_knowledge_document_chunk_log WHERE doc_id = %s ORDER BY id", doc)
    assert [status for status, _ in logs] == ["failed", "success"] and "HTTP 429" in logs[0][1]
    await kb.check_vectors(doc)


async def save_pipeline(kb, name: str, *nodes: tuple, id: str = "") -> str:
    body = {"name": f"{name}{uuid.uuid4().hex[:8]}", "nodes": [
        {"nodeType": kind, "settings": settings, "condition": condition} for kind, settings, condition in nodes
    ]}
    return (await kb.call("PUT" if id else "POST", f"/ingestion/pipelines/{id}".rstrip("/"), json=body))["id"]


async def test_pipeline_from_configuration_to_chunks(kb):
    tasks = {"tasks": [{"type": kind} for kind in ("keywords", "summary", "questions", "metadata")]}
    rewrite = {"tasks": [{"type": "context_enhance"}, {"type": "keywords"}]}
    markdown = {"all": [{"field": "fileType", "operator": "eq", "value": "MARKDOWN"}]}
    pipeline = await save_pipeline(kb, "售后", ("parser", {"allowedTypes": ["MARKDOWN", "TEXT"]}, None), ("enhancer", rewrite, markdown),
                                   ("chunker", {"maxChars": 300, "overlapChars": 0}, None), ("enricher", tasks, None))
    text = "# 规则\n\n需要整理的内容。" + "退款三天到账。" * 200
    doc = await kb.upload("a.md", text, processMode="pipeline", pipelineId=pipeline)
    assert await kb.chunk(doc) == "success"
    chunks = await kb.chunks(doc)
    assert len(chunks) > 1 and "整理好了" in chunks[0][1]
    for _, content, embedded, _ in chunks:
        assert "关键词" not in content and "\n摘要：" in embedded and "\n问题：" in embedded and "\n文档关键词：" in embedded
    await kb.check_vectors(doc)
    [[metadata]] = await kb.rows("SELECT metadata FROM t_knowledge_vector WHERE id = %s", chunks[0][0])
    assert metadata["category"] == "测试" and metadata["source_file"] == "a.md" and metadata["doc_id"] == doc
    log = (await kb.call("GET", f"/knowledge-base/docs/{doc}/chunk-logs"))["records"][0]
    assert [step["name"] for step in log["steps"]] == ["parse", "enhance", "chunk", "enrich", "embed", "persist"]
    assert log["steps"][3]["sample"]["keywords"][1] == "测试" and log["pipelineName"].startswith("售后")

    # 停用再启用，加工过的向量文本不能丢
    before = await kb.vectors(doc)
    for value in ("false", "true"):
        await kb.call("PATCH", f"/knowledge-base/docs/{doc}/enable", params={"value": value})
    assert await kb.vectors(doc) == before

    # 条件不满足就跳过；改了通道，重新分块就按新的来
    pdf = {"all": [{"field": "fileType", "operator": "eq", "value": "PDF"}]}
    await save_pipeline(kb, "改过", ("enhancer", rewrite, pdf), id=pipeline)
    assert await kb.chunk(doc) == "success"
    log = (await kb.call("GET", f"/knowledge-base/docs/{doc}/chunk-logs"))["records"][0]
    assert [(step["name"], step["status"]) for step in log["steps"]][:3] == [("parse", "success"), ("enhance", "skipped"), ("chunk", "success")]
    assert "需要整理" in (await kb.chunks(doc))[0][1]


async def test_pipeline_problems_are_explained(kb):
    with pytest.raises(AssertionError, match="分块加工至少要选一项"):
        await save_pipeline(kb, "空", ("enricher", {"tasks": []}, None))
    with pytest.raises(AssertionError, match="没有配置或已停用"):
        await save_pipeline(kb, "错", ("enricher", {"modelId": "gone", "tasks": [{"type": "summary"}]}, None))
    with pytest.raises(AssertionError, match="overlapChars"):
        await save_pipeline(kb, "错", ("chunker", {"maxChars": 100, "overlapChars": 200}, None))
    pipeline = await save_pipeline(kb, "只收PDF", ("parser", {"allowedTypes": ["PDF"]}, None))
    doc = await kb.upload("a.md", "# 标题\n\n正文", processMode="pipeline", pipelineId=pipeline)
    assert await kb.chunk(doc, 5) == "failed"
    assert (await kb.last_log(doc))[2] == "数据通道只接受 PDF，这份文件是 MARKDOWN"
    await kb.call("DELETE", f"/ingestion/pipelines/{pipeline}")
    assert await kb.chunk(doc, 5) == "failed"
    assert "已被删除" in (await kb.last_log(doc))[2]


async def test_scheduled_refresh_replaces_the_content(kb):
    await kb.fake(remote="# 远程文档\n\n第一版。\n")
    doc = await kb.scheduled("page.md")
    assert "第一版" in (await kb.chunks(doc))[0][1]
    old = kb.files()
    # 用户起的名字不能被刷新改回去
    await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={"docName": "我起的名字"})
    await kb.fake(remote="# 远程文档\n\n第二版。\n", remote_type="application/octet-stream")
    await kb.due(doc)
    assert await kb.refreshed(doc) == ("success", None)
    [chunk] = await kb.chunks(doc)
    assert "第二版" in chunk[1]
    await kb.check_vectors(doc)
    [[name, status, file_type, mime_type, url, size, operator]] = await kb.rows(
        "SELECT doc_name, status, file_type, mime_type, file_url, file_size, updated_by FROM t_knowledge_document WHERE id = %s", doc)
    assert (name, status, file_type, mime_type, operator) == ("我起的名字", "success", "markdown", "text/x-web-markdown", "system")
    assert size == len("# 远程文档\n\n第二版。\n".encode())
    # 旧文件换成了新文件，没有多留
    assert kb.files() == [url.split("/")[-1]] != old
    assert "第二版" in (await kb.client.get(f"/api/ragent/knowledge-base/docs/{doc}/file")).text
    assert (await kb.last_log(doc))[:3] == ("success", 1, None)


async def test_refresh_without_changes_does_nothing(kb):
    doc = await kb.scheduled("same.md")
    before = await kb.chunks(doc), kb.files(), await kb.last_log(doc)
    logs = "SELECT count(*) FROM t_knowledge_document_chunk_log WHERE doc_id = %s"
    count = await kb.rows(logs, doc)
    await kb.due(doc)
    assert await kb.refreshed(doc) == ("skipped", "内容哈希未变化")
    assert (await kb.chunks(doc), kb.files(), await kb.last_log(doc)) == before and await kb.rows(logs, doc) == count


async def test_refresh_retries_until_the_site_is_back(kb):
    doc = await kb.scheduled("flaky.md")
    fetched = (await kb.fake(remote="# 远程文档\n\n第二版。\n", remote_failures=2))["remote/flaky.md"]
    await kb.due(doc)
    assert await kb.refreshed(doc) == ("success", None)
    assert "第二版" in (await kb.chunks(doc))[0][1]
    assert (await kb.fake())["remote/flaky.md"] == fetched + 3


async def test_refresh_of_a_missing_page_leaves_the_document_alone(kb):
    doc = await kb.scheduled("gone.md")
    before = await kb.chunks(doc), kb.files()
    fetched = (await kb.fake(remote_failures=1000, remote_status=404))["remote/gone.md"]
    await kb.due(doc)
    status, error = await kb.refreshed(doc)
    assert status == "failed" and "404" in error
    assert (await kb.fake(remote_failures=0))["remote/gone.md"] == fetched + 3
    assert await kb.rows("SELECT status FROM t_knowledge_document WHERE id = %s", doc) == [("success",)]
    assert (await kb.chunks(doc), kb.files()) == before
    # 网站恢复后，下个周期照常刷新
    await kb.fake(remote="# 远程文档\n\n第二版。\n")
    await kb.due(doc)
    assert await kb.refreshed(doc) == ("success", None)


async def test_refresh_keeps_old_content_when_chunking_fails(kb):
    doc = await kb.scheduled("broken.md")
    before = await kb.chunks(doc), kb.files(), await kb.vectors(doc)
    await kb.fake(remote=f"# 远程文档\n\n第二版{FAIL}。\n")
    await kb.due(doc)
    status, error = await kb.refreshed(doc)
    assert status == "failed" and error
    assert await kb.finished(doc, 5) == "failed"
    assert (await kb.chunks(doc), kb.files(), await kb.vectors(doc)) == before
    assert "第一版" in (await kb.client.get(f"/api/ragent/knowledge-base/docs/{doc}/file")).text
    await kb.fake(remote="# 远程文档\n\n第三版。\n")
    await kb.due(doc)
    assert await kb.refreshed(doc) == ("success", None)
    assert await kb.finished(doc, 5) == "success" and "第三版" in (await kb.chunks(doc))[0][1]


async def fetching(kb, path: str) -> str:
    """一篇内容变了、正在抓取的文档，抓取还要几秒才结束。"""
    doc = await kb.scheduled(path)
    fetched = (await kb.fake(remote="# 远程文档\n\n第二版。\n", remote_delay=4))[f"remote/{path}"]
    await kb.due(doc)
    for _ in range(100):
        if (await kb.fake())[f"remote/{path}"] > fetched:
            return doc
        await asyncio.sleep(0.1)
    raise AssertionError("没有开始抓取")


async def test_chunking_by_hand_while_refreshing(kb):
    doc = await fetching(kb, "busy.md")
    with pytest.raises(AssertionError, match="正在进行中"):
        await kb.call("POST", f"/knowledge-base/docs/{doc}/chunk")
    # 没抢到就什么都不改，刷新照常做完
    assert await kb.rows("SELECT status FROM t_knowledge_document WHERE id = %s", doc) == [("success",)]
    assert await kb.refreshed(doc) == ("success", None)
    assert "第二版" in (await kb.chunks(doc))[0][1]


async def test_refresh_is_skipped_while_chunking_by_hand(kb):
    doc = await kb.scheduled("manual.md")
    await kb.fake(delay=3, remote="# 远程文档\n\n第二版。\n")
    await kb.call("POST", f"/knowledge-base/docs/{doc}/chunk")
    await kb.due(doc)
    assert await kb.refreshed(doc) == ("skipped", "到点时文档正在处理，跳过这次")
    assert await kb.finished(doc, 5) == "success" and "第一版" in (await kb.chunks(doc))[0][1]


async def test_document_deleted_while_refreshing(kb):
    doc = await fetching(kb, "deleted.md")
    await kb.call("DELETE", f"/knowledge-base/docs/{doc}")
    await asyncio.sleep(6)
    assert await kb.chunks(doc) == [] and await kb.vectors(doc) == {} and kb.files() == []
    for table in ("t_knowledge_task WHERE biz_id", "t_knowledge_document_schedule WHERE doc_id", "t_knowledge_document_chunk_log WHERE doc_id"):
        assert await kb.rows(f"SELECT 1 FROM {table} = %s", doc) == []


async def test_document_disabled_while_refreshing(kb):
    doc = await fetching(kb, "disabled.md")
    files = kb.files()
    await kb.call("PATCH", f"/knowledge-base/docs/{doc}/enable", params={"value": "false"})
    await asyncio.sleep(6)
    assert await kb.vectors(doc) == {} and kb.files() == files
    assert await kb.rows("SELECT status, enabled FROM t_knowledge_document WHERE id = %s", doc) == [("success", 0)]
    [chunk] = await kb.chunks(doc)
    assert "第一版" in chunk[1] and chunk[3] == 0
    assert await kb.rows("SELECT 1 FROM t_knowledge_task WHERE biz_id = %s", doc) == []


DOC_AND_SCHEDULE = ("SELECT doc_name, source_location, file_url, status, last_etag, last_modified, last_content_hash "
                    "FROM t_knowledge_document d JOIN t_knowledge_document_schedule s ON s.doc_id = d.id WHERE d.id = %s")


async def test_changing_the_address_fetches_the_new_file(kb):
    doc = await kb.scheduled("old.md")
    old = kb.files()
    address = f"{FAKES}/remote/new.csv"
    await kb.fake(pages={"new.csv": "编号,名称\n1,新内容\n"})
    await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={"docName": "搬家", "sourceLocation": f" {address} "})
    [[name, location, url, status, *fingerprint]] = await kb.rows(DOC_AND_SCHEDULE, doc)
    assert (name, location, status, fingerprint) == ("搬家", address, "pending", [None] * 3)
    assert kb.files() == [url.split("/")[-1]] != old
    size = len("编号,名称\n1,新内容\n".encode())
    assert await kb.rows("SELECT file_type, mime_type, file_size FROM t_knowledge_document WHERE id = %s", doc) == [("csv", "text/csv", size)]
    # 重新分块前旧内容还能搜到，分完就是新的
    assert "第一版" in (await kb.chunks(doc))[0][1]
    assert await kb.chunk(doc) == "success"
    assert "新内容" in (await kb.chunks(doc))[0][1]
    # 以后定时刷新也抓新地址；地址没变时保存，不重新抓取
    await kb.due(doc)
    assert await kb.refreshed(doc) == ("success", None)
    fetched, before = await kb.fake(), await kb.rows(DOC_AND_SCHEDULE, doc)
    await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={"docName": "搬家", "sourceLocation": address})
    assert await kb.fake() == fetched and await kb.rows(DOC_AND_SCHEDULE, doc) == before


@pytest.mark.parametrize(("path", "message"), [("missing.md", "404"), ("mineru-result.zip", "暂不支持的文件类型")])
async def test_a_bad_address_changes_nothing(kb, path, message):
    doc = await kb.scheduled("good.md")
    before = await kb.rows(DOC_AND_SCHEDULE, doc), await kb.chunks(doc), kb.files()
    await kb.fake(remote_failures=1000 if path == "missing.md" else 0, remote_status=404)
    with pytest.raises(AssertionError, match=message):
        await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={"docName": "改名", "sourceLocation": f"{FAKES}/remote/{path}"})
    assert (await kb.rows(DOC_AND_SCHEDULE, doc), await kb.chunks(doc), kb.files()) == before


async def test_schedules_follow_the_configured_interval(kb):
    """测试环境的最小间隔是 30 秒，不是默认的 60。"""
    # 每天凌晨 3 点连着跑两次，中间隔 20 秒或 30 秒。测试期间不会真的到点
    too_often, just_right = "0,20 0 3 * * *", "0,30 0 3 * * *"
    for cron, message in ((too_often, "不能小于 30 秒"), ("乱写", "定时表达式不合法")):
        with pytest.raises(AssertionError, match=message):
            await kb.remote("often.md", scheduleEnabled="true", scheduleCron=cron)
    assert kb.files() == []
    doc = await kb.remote("often.md", scheduleEnabled="true", scheduleCron=just_right)
    other = await kb.scheduled("daily.md")
    for cron, message in ((too_often, "不能小于 30 秒"), ("乱写", "定时表达式不合法")):
        with pytest.raises(AssertionError, match=message):
            await kb.call("PUT", f"/knowledge-base/docs/{other}", json={"docName": "改", "scheduleCron": cron})
    cron = "SELECT schedule_cron FROM t_knowledge_document WHERE id = ANY(%s) ORDER BY schedule_cron"
    assert await kb.rows(cron, [doc, other]) == [("0 0 3 * * *",), (just_right,)]
    await kb.call("PUT", f"/knowledge-base/docs/{other}", json={"docName": "改", "scheduleCron": just_right})
    assert await kb.rows(cron, [doc, other]) == [(just_right,)] * 2
    assert await kb.rows("SELECT cron_expr, enabled FROM t_knowledge_document_schedule WHERE doc_id = %s", other) == [(just_right, 1)]


async def test_deleted_documents_are_not_counted_or_found(kb):
    keep, gone = await kb.upload("keep.md", "# 留\n"), await kb.upload("gone.md", "# 删\n")

    async def seen() -> tuple:
        [base] = [item for item in (await kb.call("GET", "/knowledge-base", params={"size": 100, "name": kb.collection}))["records"]
                  if item["id"] == kb.id]
        page = await kb.call("GET", f"/knowledge-base/{kb.id}/docs", params={"size": 100})
        found = [item["id"] for name in ("keep", "gone")
                 for item in await kb.call("GET", "/knowledge-base/docs/search", params={"keyword": name, "limit": 20}) if item["kbId"] == kb.id]
        return base["documentCount"], {item["id"] for item in page["records"]}, set(found)

    assert await seen() == (2, {keep, gone}, {keep, gone})
    await kb.call("DELETE", f"/knowledge-base/docs/{gone}")
    assert await seen() == (1, {keep}, {keep})
    # 还有文档的知识库不能删
    with pytest.raises(AssertionError, match="还有文档"):
        await kb.call("DELETE", f"/knowledge-base/{kb.id}")


async def test_address_changed_while_refreshing(kb):
    """刷新抓的还是旧地址，抓回来也不能用。"""
    doc = await fetching(kb, "moving.md")
    await kb.fake(remote_delay=0, pages={"moved.md": "# 新地址\n\n新内容。\n"})
    await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={"docName": "搬家", "sourceLocation": f"{FAKES}/remote/moved.md"})
    files = kb.files()
    await asyncio.sleep(6)
    assert await kb.rows("SELECT 1 FROM t_knowledge_task WHERE biz_id = %s", doc) == []
    assert kb.files() == files and len(files) == 1 and "第一版" in (await kb.chunks(doc))[0][1]
    assert await kb.rows("SELECT status FROM t_knowledge_document WHERE id = %s", doc) == [("pending",)]
    assert await kb.chunk(doc) == "success"
    assert "新内容" in (await kb.chunks(doc))[0][1]


async def test_refreshed_while_the_new_address_is_fetched(kb):
    """新地址很慢，还没抓完，定时刷新先换了文件。这时再换，刷新存的那个文件就没人清理了。"""
    doc = await kb.scheduled("fast.md")
    await kb.fake(remote="# 远程文档\n\n第二版。\n", remote_delay=4)
    request = asyncio.create_task(kb.call("PUT", f"/knowledge-base/docs/{doc}", json={"docName": "搬家", "sourceLocation": f"{FAKES}/remote/slow.md"}))
    while not (await kb.fake()).get("remote/slow.md"):
        await asyncio.sleep(0.1)
    await kb.fake(remote_delay=0)
    await kb.due(doc)
    assert await kb.refreshed(doc) == ("success", None)
    before = await kb.rows(DOC_AND_SCHEDULE, doc)
    assert not request.done()
    with pytest.raises(AssertionError, match="刚被改过"):
        await request
    assert await kb.rows(DOC_AND_SCHEDULE, doc) == before and kb.files() == [before[0][2].split("/")[-1]]


@pytest.mark.parametrize(("method", "path", "body", "message"), [
    ("DELETE", "", None, "正在分块中，无法删除"),
    ("PATCH", "/enable?value=false", None, "正在分块中，无法修改"),
    ("PUT", "", {"docName": "改名"}, "正在分块中，无法修改"),
], ids=["delete", "disable", "edit"])
async def test_refresh_that_starts_first_wins(kb, method, path, body, message):
    """接口查状态时还没开始分块，等到要改的时候刷新已经抢先开始了。"""
    doc = await kb.scheduled("race.md")
    before = await kb.chunks(doc), await kb.vectors(doc), kb.files()
    async with kb.db.transaction():
        await kb.db.execute("UPDATE t_knowledge_document SET status = 'running' WHERE id = %s", (doc,))
        request = asyncio.create_task(kb.call(method, f"/knowledge-base/docs/{doc}{path}", json=body))
        await asyncio.sleep(1)
        assert not request.done()
    with pytest.raises(AssertionError, match=message):
        await request
    assert (await kb.chunks(doc), await kb.vectors(doc), kb.files()) == before
    assert await kb.rows("SELECT status, enabled, doc_name FROM t_knowledge_document WHERE id = %s", doc) == [("running", 1, "race.md")]
    assert await kb.rows("SELECT enabled FROM t_knowledge_document_schedule WHERE doc_id = %s", doc) == [(1,)]
    await kb.db.execute("UPDATE t_knowledge_document SET status = 'success' WHERE id = %s", (doc,))


async def test_refresh_stops_when_the_task_was_taken_over(kb):
    """抓取太久任务被别人接手了，就不能再动文档，否则没人负责把它从处理中带出来。"""
    doc = await fetching(kb, "taken.md")
    before = await kb.chunks(doc), kb.files()
    await kb.db.execute("UPDATE t_knowledge_task SET lock_owner = '别人' WHERE biz_id = %s", (doc,))
    await asyncio.sleep(6)
    assert await kb.rows("SELECT status FROM t_knowledge_document WHERE id = %s", doc) == [("success",)]
    assert (await kb.chunks(doc), kb.files()) == before
    await kb.fake(remote_delay=0)
    await kb.db.execute("UPDATE t_knowledge_task SET next_run_time = now() WHERE biz_id = %s", (doc,))
    assert await kb.refreshed(doc) == ("success", None)


async def test_bad_cron_turns_the_schedule_off(kb):
    doc = await kb.scheduled("cron.md")
    await kb.db.execute("UPDATE t_knowledge_document_schedule SET cron_expr = '不是表达式' WHERE doc_id = %s", (doc,))
    await kb.due(doc)
    status, error = await kb.refreshed(doc)
    assert status == "failed" and "已关闭定时" in error
    assert await kb.rows("SELECT enabled, next_run_time FROM t_knowledge_document_schedule WHERE doc_id = %s", doc) == [(0, None)]


async def test_every_due_document_is_refreshed_once(kb):
    """很多文档同时到点，每篇只抓取一次、只分块一次。同一个库上起几个 Java 实例都一样。"""
    paths = [f"due{i}.md" for i in range(30)]
    docs = await asyncio.gather(*(kb.scheduled(path) for path in paths))
    before = await kb.fake(remote="# 远程文档\n\n第二版。\n", remote_delay=3)
    # 先挡住登记，等几个实例都扫到同一批，再一起放开
    async with await psycopg.AsyncConnection.connect(**load_settings().pg_params) as gate:
        await gate.execute("LOCK TABLE t_knowledge_task IN SHARE MODE")
        await kb.due(*docs)
        await asyncio.sleep(1.5)
    await asyncio.sleep(1.5)
    # 没抢到的那个什么都不能写，不然会记成“跳过这次”
    assert set(await kb.rows("SELECT last_status FROM t_knowledge_document_schedule WHERE doc_id = ANY(%s)", docs)) == {("success",)}
    assert set(await asyncio.gather(*(kb.refreshed(doc) for doc in docs))) == {("success", None)}
    after = await kb.fake()
    assert [after[f"remote/{path}"] - before[f"remote/{path}"] for path in paths] == [1] * 30
    # 导入后分块一次，准备时刷新一次，这次刷新一次
    logs = await kb.rows("SELECT count(*) FROM t_knowledge_document_chunk_log WHERE doc_id = ANY(%s) GROUP BY doc_id", docs)
    assert logs == [(3,)] * 30 and len(kb.files()) == 30


@pytest.mark.parametrize(("path", "declared", "content", "file_type", "mime_type"), [
    # 很多网站对所有文件都说是通用类型
    ("a.md", "application/octet-stream", "# 标题\n\n正文", "markdown", "text/x-web-markdown"),
    ("a.csv", "text/plain; charset=utf-8", "城市,人口\n北京,1\n", "csv", "text/csv"),
    # 网址没有扩展名，内容又只看得出是文本，才听源站的
    ("guide", "text/markdown; charset=utf-8", "# 标题\n\n正文", "markdown", "text/x-web-markdown"),
    ("export", "text/csv", "城市,人口\n北京,1\n", "csv", "text/csv"),
    ("page", "application/octet-stream", "<!DOCTYPE html><html><body><p>正文</p></body></html>", "html", "text/html"),
])
async def test_remote_files_are_recognised_by_content(kb, path, declared, content, file_type, mime_type):
    await kb.fake(remote=content, remote_type=declared)
    doc = await kb.remote(path)
    assert await kb.chunk(doc) == "success"
    assert await kb.rows("SELECT file_type, mime_type FROM t_knowledge_document WHERE id = %s", doc) == [(file_type, mime_type)]


async def test_renaming_does_not_change_how_a_file_is_parsed(kb):
    doc = await kb.upload("cities.csv", "城市,人口\n北京,2100万\n上海,2400万\n")
    assert await kb.chunk(doc) == "success"
    before = [item[1:3] for item in await kb.chunks(doc)]
    await kb.call("PUT", f"/knowledge-base/docs/{doc}", json={"docName": "各城市人口"})
    assert await kb.chunk(doc) == "success"
    assert [item[1:3] for item in await kb.chunks(doc)] == before
