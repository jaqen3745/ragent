"""故障：进程被杀、外部服务出错、很多文档一起来。会杀掉正在跑的服务，所以要单独开启。

    RAGENT_INGEST_FAULTS=1 RAGENT_INGEST_JAVA_URL=http://127.0.0.1:9192 uv run pytest tests/ingest/test_faults.py

Java 只能起一个实例，否则任务会被另一个领走。服务要由 scripts/infra.sh 启动，RAGENT_INGEST_UNIT、RAGENT_INGEST_JAVA_UNIT 是它们的 systemd 单元名。
"""

import asyncio
import os
import subprocess
import time
import zipfile
from pathlib import Path

import httpx
import pytest

from tests.ingest.baseline import FILES, FIXTURES
from tests.ingest.conftest import JAVA, Knowledge

INGEST_UNIT = os.environ.get("RAGENT_INGEST_UNIT", "ragent-py-ingest-9099")
JAVA_UNIT = os.environ.get("RAGENT_INGEST_JAVA_UNIT", "ragent-py-java-9192")

pytestmark = pytest.mark.skipif(not (JAVA and os.environ.get("RAGENT_INGEST_FAULTS")), reason="没有设置 RAGENT_INGEST_FAULTS")

LONG = "# 说明\n\n" + "".join(f"第 {i} 条，退款三天到账，超过时间联系客服。" for i in range(400))


def kill_and_restart(unit: str) -> None:
    """直接杀掉，再用同样的命令起来。临时单元停掉就没了，所以先记下启动命令。"""
    def show(name: str) -> str:
        return subprocess.run(["systemctl", "show", unit, "-p", name, "--value"], check=True, capture_output=True, text=True).stdout.strip()

    command = show("ExecStart").split("argv[]=")[1].split(" ;")[0].split()
    environment = Path(f"/proc/{show('MainPID')}/environ").read_bytes().split(b"\0")
    directory = show("WorkingDirectory")
    subprocess.run(["systemctl", "kill", "-s", "KILL", unit], check=True)
    subprocess.run(["systemctl", "reset-failed", unit], check=False, capture_output=True)
    time.sleep(1)
    options = [f"--setenv={item.decode()}" for item in environment if b"=" in item and not item.startswith((b"INVOCATION", b"JOURNAL", b"SYSTEMD"))]
    subprocess.run(["systemctl", "reset-failed", unit], check=False, capture_output=True)
    subprocess.run(["systemd-run", "-q", "--unit", unit, f"--working-directory={directory}", *options, *command], check=True)


async def java_is_back() -> None:
    async with httpx.AsyncClient() as client:
        for _ in range(120):
            try:
                await client.get(f"{JAVA}/api/ragent/system/settings")
                return
            except httpx.HTTPError:
                await asyncio.sleep(0.5)
    raise AssertionError("Java 没有起来")


async def start(kb: Knowledge, doc: str) -> None:
    await kb.call("POST", f"/knowledge-base/docs/{doc}/chunk")


async def check_result(kb: Knowledge, doc: str) -> None:
    """成功了，而且没有重复的分块。"""
    chunks = await kb.chunks(doc)
    [[count]] = await kb.rows("SELECT chunk_count FROM t_knowledge_document WHERE id = %s", doc)
    assert len(chunks) == count and len({item[1] for item in chunks}) == len(chunks)
    await kb.check_vectors(doc)
    running = await kb.rows("SELECT id FROM t_knowledge_document_chunk_log WHERE doc_id = %s AND status = 'running'", doc)
    left = await kb.rows("SELECT status FROM t_knowledge_task WHERE biz_id = %s", doc)
    assert running == [] and left == []


async def test_ingest_service_killed_halfway(kb):
    doc = await kb.upload("a.md", LONG, {"maxChars": 200, "overlapChars": 0, "toleranceFactor": 1})
    await kb.fake(delay=2)
    await start(kb, doc)
    await asyncio.sleep(3)
    await asyncio.to_thread(kill_and_restart, INGEST_UNIT)
    await kb.fake(delay=0)
    assert await kb.finished(doc, 60) == "success"
    logs = await kb.rows("SELECT status, error_message FROM t_knowledge_document_chunk_log WHERE doc_id = %s ORDER BY id", doc)
    assert logs[0][0] == "failed" and "入库服务" in logs[0][1]
    await check_result(kb, doc)


async def test_java_killed_halfway(kb):
    doc = await kb.upload("a.md", LONG, {"maxChars": 200, "overlapChars": 0, "toleranceFactor": 1})
    await kb.fake(delay=2)
    await start(kb, doc)
    await asyncio.sleep(3)
    before = (await kb.fake())["embeddings"]
    await asyncio.to_thread(kill_and_restart, JAVA_UNIT)
    await asyncio.sleep(3)
    # 连接断了，Python 那边也停下来，不再接着花钱
    stopped = (await kb.fake())["embeddings"]
    assert stopped - before <= 2
    await java_is_back()
    await kb.fake(delay=0)
    # 任务租期 2 分钟，过期后重新领取
    await kb.db.execute("UPDATE t_knowledge_task SET next_run_time = now() WHERE biz_id = %s", (doc,))
    assert await kb.finished(doc, 150) == "success"
    logs = await kb.rows("SELECT status, error_message FROM t_knowledge_document_chunk_log WHERE doc_id = %s ORDER BY id", doc)
    assert logs[0] == ("failed", "处理途中服务中断") and logs[-1][0] == "success"
    await check_result(kb, doc)


async def test_given_up_after_too_many_crashes(kb):
    """每次都把服务带崩的文档，试够次数就放弃，不能停在处理中。"""
    doc = await kb.upload("a.md", LONG)
    await kb.fake(delay=5)
    await start(kb, doc)
    await asyncio.sleep(2)
    await kb.db.execute("UPDATE t_knowledge_task SET attempts = 3 WHERE biz_id = %s", (doc,))
    await asyncio.to_thread(kill_and_restart, JAVA_UNIT)
    await java_is_back()
    await kb.db.execute("UPDATE t_knowledge_task SET next_run_time = now() WHERE biz_id = %s", (doc,))
    assert await kb.finished(doc, 20) == "failed"
    status, _, error, _, _ = await kb.last_log(doc)
    assert (status, error) == ("failed", "处理途中服务中断")
    # 可以手工再来一次
    await kb.fake(delay=0)
    assert await kb.chunk(doc) == "success"


async def test_many_documents_at_once(kb):
    names = ["merchant-manual.md", "service-notes.txt", "order-records.csv", "refund-flow.png"]
    files = [(name, (FIXTURES / "documents" / name).read_bytes()) for name in names] + [
        (name, (FILES / name).read_bytes()) for name in ("excel-large.xlsx", "excel-large.xls", "office.docx", "page.html", "office.rtf", "gbk.csv")
    ]
    await kb.fake(delay=0.2)
    docs = await asyncio.gather(*(kb.upload(name, data) for name, data in files * 2))
    await asyncio.gather(*(start(kb, doc) for doc in docs))
    assert await asyncio.gather(*(kb.finished(doc, 60) for doc in docs)) == ["success"] * 20
    for doc in docs:
        await kb.check_vectors(doc)


async def test_image_that_cannot_be_described(kb):
    """单张图片识别不出来，这份文档就没有内容，要失败；文档里的插图识别不出来，只影响那张图。"""
    await kb.fake(failures=1000, status=500)
    image = await kb.upload("photo.png", (FILES / "photo.png").read_bytes())
    await start(kb, image)
    await asyncio.sleep(2)
    status, _, error, _, _ = await kb.last_log(image)
    assert status == "failed" and "图片识别失败" in error
    await kb.fake(failures=0)
    assert await kb.finished(image, 40) == "success"


async def test_mineru_that_never_finishes(kb):
    """超时由 MINERU_TIMEOUTSECONDS 决定，测试环境设成 5 秒。"""
    if os.environ.get("MINERU_TIMEOUTSECONDS") != "5":
        pytest.skip("没有把 MinerU 的超时调短")
    await kb.fake(mineru_stuck=True)
    doc = await kb.upload("a.pdf", (FIXTURES / "documents/merchant-manual.pdf").read_bytes())
    await start(kb, doc)
    await asyncio.sleep(8)
    status, _, error, _, _ = await kb.last_log(doc)
    assert status == "failed" and "超过 5 秒没有完成" in error
    await kb.fake(mineru_stuck=False)
    assert await kb.finished(doc, 40) == "success"


async def test_large_files(kb):
    """三份各约 5MB、三千块，一起处理。更大的只会更慢：写一条向量要更新索引，十毫秒上下。"""
    line = "，商家提交订单后等待审核，退款需要三个工作日到账，物流状态 status=OK。"
    text = "".join(f"第 {i} 条{line}\n" for i in range(38_000))
    table = "编号,名称,说明\n" + "".join(f"{i},商品{i},第 {i} 件{line}\n" for i in range(32_000))
    docs = [await kb.upload("big.txt", text), await kb.upload("big.csv", table), await kb.upload("big.md", "# 标题\n\n" + text.replace("\n", "\n\n"))]
    started = time.monotonic()
    for doc in docs:
        await start(kb, doc)
    assert await asyncio.gather(*(kb.finished(doc, 200) for doc in docs)) == ["success"] * 3
    for doc in docs:
        [[count, saved, vectors]] = await kb.rows(
            "SELECT d.chunk_count, (SELECT count(*) FROM t_knowledge_chunk WHERE doc_id = d.id AND deleted = 0), "
            "(SELECT count(*) FROM t_knowledge_vector WHERE metadata->>'doc_id' = d.id) FROM t_knowledge_document d WHERE d.id = %s", doc)
        assert count == saved == vectors > 1000
        print(f"{count} 块", end="，")
    print(f"三份共 {time.monotonic() - started:.0f} 秒")


async def test_zip_bomb(kb, tmp_path):
    bomb = tmp_path / "bomb.xlsx"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        with archive.open("xl/worksheets/sheet1.xml", "w", force_zip64=True) as sheet:
            for _ in range(1100):
                sheet.write(bytes(1024 * 1024))
    doc = await kb.upload("bomb.xlsx", bomb.read_bytes())
    await start(kb, doc)
    assert await kb.finished(doc, 10) == "failed"
    assert "解压后太大" in (await kb.last_log(doc))[2]
