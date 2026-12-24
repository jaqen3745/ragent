"""后台管理接口：知识库、用户、数据通道、意图树、关键词映射的增删改。"""

import asyncio
import json
import os
import uuid

import pytest
from psycopg_pool import AsyncConnectionPool

from ragent_agent.config import load_settings
from ragent_agent.retrieval.repository import RetrievalRepository

pytestmark = pytest.mark.skipif(not os.environ.get("RAGENT_INGEST_JAVA_URL"), reason="没有设置 RAGENT_INGEST_JAVA_URL")

CLEANUP = "SELECT status FROM t_knowledge_task WHERE type = 'knowledge_base_cleanup' AND payload = %s"


async def create_kb(kb, name: str, collection: str, **options) -> str:
    [[model]] = await kb.rows("SELECT embedding_model FROM t_knowledge_base WHERE id = %s", kb.id)
    body = {"name": name, "collectionName": collection, "embeddingModel": model}
    return await kb.call("POST", "/knowledge-base", json=body, **options)


async def test_a_deleted_knowledge_base_can_be_created_again(kb):
    name = f"again{uuid.uuid4().hex[:8]}"
    await kb.call("DELETE", f"/knowledge-base/{await create_kb(kb, name, name)}")
    for _ in range(60):
        if not await kb.rows(CLEANUP, name):
            break
        await asyncio.sleep(0.5)
    await kb.call("DELETE", f"/knowledge-base/{await create_kb(kb, name, name)}")


async def test_a_name_still_being_cleaned_up_is_not_reused(kb):
    """清理按 Collection 名删，这时重建会把新知识库的数据一起删掉。"""
    name = f"busy{uuid.uuid4().hex[:8]}"
    await kb.db.execute("INSERT INTO t_knowledge_task (type, biz_id, payload, status, next_run_time) VALUES "
                        "('knowledge_base_cleanup', %s, %s, 'running', now() + interval '1 hour')", (name, name))
    with pytest.raises(AssertionError, match="还在清理"):
        await create_kb(kb, name, name)
    # 清理彻底失败的，再建一次会让它重新开始，做完就能建了
    await kb.db.execute("UPDATE t_knowledge_task SET status = 'failed', attempts = 10, next_run_time = now() WHERE payload = %s", (name,))
    with pytest.raises(AssertionError, match="还在清理"):
        await create_kb(kb, name, name)
    for _ in range(60):
        if not await kb.rows(CLEANUP, name):
            break
        await asyncio.sleep(0.5)
    await create_kb(kb, name, name)


async def test_knowledge_base_names_ignore_spaces(kb):
    name = f"名 字{uuid.uuid4().hex[:8]}"
    first = await create_kb(kb, f" {name} ", f"a{uuid.uuid4().hex[:8]}")
    assert await kb.rows("SELECT name FROM t_knowledge_base WHERE id = %s", first) == [(name,)]
    with pytest.raises(AssertionError, match="已存在"):
        await create_kb(kb, name.replace(" ", ""), f"b{uuid.uuid4().hex[:8]}")
    with pytest.raises(AssertionError, match="已存在"):
        await kb.call("PUT", f"/knowledge-base/{kb.id}", json={"name": name.replace(" ", "  ")})
    # 只改自己名字里的空格不算重名
    await kb.call("PUT", f"/knowledge-base/{first}", json={"name": name.replace(" ", "")})


async def test_users_can_be_created_again_and_have_long_names(kb):
    name = uuid.uuid4().hex * 2
    body = {"username": name, "password": "first-pass", "role": "admin"}
    await kb.call("DELETE", f"/users/{await kb.call('POST', '/users', json=body)}")
    user = await kb.call("POST", "/users", json=body)
    token = (await kb.call("POST", "/auth/login", json=body))["token"]
    short = f"long{uuid.uuid4().hex[:8]}"
    created = await create_kb(kb, short, short, headers={"Authorization": token})
    assert await kb.rows("SELECT created_by FROM t_knowledge_base WHERE id = %s", created) == [(name,)]
    with pytest.raises(AssertionError, match="64"):
        await kb.call("POST", "/users", json=body | {"username": name + "x"})
    with pytest.raises(AssertionError, match="64"):
        await kb.call("PUT", f"/users/{user}", json={"username": name + "x"})


async def test_a_pipeline_name_can_be_deleted_twice(kb):
    name = f"通道{uuid.uuid4().hex[:8]}"
    for _ in range(2):
        created = await kb.call("POST", "/ingestion/pipelines", json={"name": name, "nodes": []})
        await kb.call("DELETE", f"/ingestion/pipelines/{created['id']}")


class Intents:
    def __init__(self, kb):
        self.kb = kb
        self.mark = f"t{uuid.uuid4().hex[:8]}"

    def code(self, name: str) -> str:
        return f"{self.mark}-{name}"

    async def add(self, name: str, parent: str | None = None, **fields) -> str:
        body = {"intentCode": self.code(name), "name": name, "level": 0, "kind": 1, "parentCode": parent and self.code(parent)}
        return await self.kb.call("POST", "/intent-tree", json=body | fields)

    async def edit(self, id: str, **fields) -> None:
        await self.kb.call("PUT", f"/intent-tree/{id}", json=fields)

    async def tree(self) -> dict:
        """只看这次建的节点：{名字: {下级...}}"""
        def shape(nodes):
            return {node["name"]: shape(node.get("children") or []) for node in nodes if node["intentCode"].startswith(self.mark)}
        return shape(await self.kb.call("GET", "/intent-tree/trees"))


@pytest.fixture
async def intents(kb):
    intents = Intents(kb)
    yield intents
    await kb.db.execute("DELETE FROM t_intent_node WHERE intent_code LIKE %s", (intents.mark + "%",))


async def test_intent_nodes_never_leave_their_children_behind(kb, intents):
    top = await intents.add("上")
    middle = await intents.add("中", "上")
    leaf = await intents.add("下", "中")
    with pytest.raises(AssertionError, match="子节点"):
        await kb.call("DELETE", f"/intent-tree/{middle}")
    with pytest.raises(AssertionError, match="子节点"):
        await intents.edit(top, enabled=0)
    # 只改名字，不受影响；从下往上停用、删除都可以
    await intents.edit(top, name="上", enabled=1)
    for id in (leaf, middle, top):
        await intents.edit(id, enabled=0)
    # 本来就停用的，再保存一次不该被拦
    await intents.edit(leaf, enabled=1)
    await intents.edit(top, name="上", enabled=0)
    for id in (leaf, middle, top):
        await kb.call("DELETE", f"/intent-tree/{id}")
    assert await intents.tree() == {}


async def test_intent_parents_are_checked(intents):
    top = await intents.add("上")
    middle = await intents.add("中", "上")
    leaf = await intents.add("下", "中")
    for parent in ("上", "中", "下"):
        with pytest.raises(AssertionError, match="父节点"):
            await intents.edit(top, parentCode=intents.code(parent))
    with pytest.raises(AssertionError, match="父节点"):
        await intents.edit(leaf, parentCode=intents.code("没有"))
    with pytest.raises(AssertionError, match="父节点"):
        await intents.add("新", "没有")
    # 不传就是不改，传空字符串是放到顶层
    await intents.edit(middle, name="中")
    assert await intents.tree() == {"上": {"中": {"下": {}}}}
    await intents.edit(leaf, parentCode="")
    await intents.edit(middle, parentCode="")
    assert await intents.tree() == {"上": {}, "中": {}, "下": {}}
    await intents.edit(leaf, parentCode=intents.code("上"))
    assert await intents.tree() == {"上": {"下": {}}, "中": {}}


async def test_lost_intent_nodes_show_up_as_top_level(kb, intents):
    """直接改库造出来的：父节点没了，或者互为父子。"""
    top = await intents.add("上")
    await intents.add("甲", "上")
    a = await intents.add("乙")
    b = await intents.add("丙", "乙")
    await intents.add("丁", "丙")
    await kb.db.execute("UPDATE t_intent_node SET deleted = 1 WHERE id = %s", (top,))
    await kb.db.execute("UPDATE t_intent_node SET parent_code = %s WHERE id = %s", (intents.code("丙"), a))
    assert await intents.tree() == {"甲": {}, "乙": {"丙": {"丁": {}}}}
    # 绕成圈的能改回来，批量操作也不会卡死
    with pytest.raises(AssertionError, match="子节点"):
        await kb.call("POST", "/intent-tree/batch/disable", json={"ids": [b]})
    await intents.edit(a, parentCode="")
    assert await intents.tree() == {"甲": {}, "乙": {"丙": {"丁": {}}}}
    assert await kb.rows("SELECT parent_code FROM t_intent_node WHERE id = %s", a) == [(None,)]


async def test_intent_examples_are_kept_as_written(kb, intents):
    async def saved() -> list[str]:
        [[raw]] = await kb.rows("SELECT examples FROM t_intent_node WHERE id = %s", id)
        return json.loads(raw)

    examples = ['带"引号"和\\反斜杠', "a<b> & c='d'", "换\n行", "😀"]
    id = await intents.add("示例", examples=examples)
    assert await saved() == examples
    await intents.edit(id, name="示例")
    assert await saved() == examples
    await intents.edit(id, examples=examples[::-1])
    assert await saved() == examples[::-1]
    await intents.edit(id, examples=[])
    assert await saved() == []


async def test_top_k_goes_back_to_the_default(kb, intents):
    id = await intents.add("节点", topK=7)
    top_k = "SELECT top_k FROM t_intent_node WHERE id = %s"
    await intents.edit(id, name="节点")
    assert await kb.rows(top_k, id) == [(7,)]
    await intents.edit(id, topK=0)
    assert await kb.rows(top_k, id) == [(None,)]
    with pytest.raises(AssertionError, match="TopK"):
        await intents.edit(id, topK=-1)


@pytest.mark.parametrize(("path", "table", "body", "optional"), [
    ("/sample-questions", "t_sample_question", {"question": "问题"}, ("title", "description")),
    ("/mappings", "t_query_term_mapping", {"sourceTerm": "清空测试词", "targetTerm": "新词", "enabled": False}, ("remark",)),
    ("/users", "t_user", {"username": "", "password": "p", "role": "user"}, ("avatar",)),
], ids=["sample-question", "mapping", "user"])
async def test_cleared_fields_are_saved(kb, path, table, body, optional):
    if "username" in body:
        body = body | {"username": f"clear{uuid.uuid4().hex[:8]}"}
    id = await kb.call("POST", path, json=body | dict.fromkeys(optional, "有内容"))
    try:
        saved = f"SELECT {', '.join(optional)} FROM {table} WHERE id = %s"
        await kb.call("PUT", f"{path}/{id}", json={})
        assert await kb.rows(saved, id) == [("有内容",) * len(optional)]
        await kb.call("PUT", f"{path}/{id}", json=dict.fromkeys(optional, " "))
        assert await kb.rows(saved, id) == [(None,) * len(optional)]
    finally:
        await kb.call("DELETE", f"{path}/{id}")


async def test_errors_say_what_is_wrong(kb):
    def form(**changes):
        fields = {"sourceType": "file", "processMode": "chunk"} | changes
        return {key: (None, value) for key, value in fields.items()} | {"file": ("a.md", b"x")}

    upload = f"/knowledge-base/{kb.id}/docs/upload"
    for method, path, options, message in (
        ("POST", upload, {"files": form() | {"file": ("a.md", b"")}}, "上传文件不能为空"),
        ("POST", upload, {"files": form(processMode="x")}, "不支持的处理模式: x"),
        ("POST", upload, {"files": form(sourceType="x")}, "不支持的来源类型: x"),
        ("POST", "/sample-questions", {"json": {"question": "长" * 300}}, "内容太长，请缩短后再试"),
        ("POST", "/ingestion/pipelines", {"json": {"name": "长" * 120, "nodes": []}}, "内容太长，请缩短后再试"),
        ("GET", "/rag/eval", {}, "请求参数不对"),
        ("GET", "/users", {"params": {"current": "x"}}, "请求参数不对"),
        ("PATCH", f"/knowledge-base/docs/{kb.id}/enable", {"params": {"value": "x"}}, "请求参数不对"),
        ("POST", "/sample-questions", {"content": "{", "headers": {"Content-Type": "application/json"}}, "请求参数不对"),
        ("POST", "/sample-questions", {"content": "x"}, "请求参数不对"),
        ("GET", "/no-such", {}, "接口不存在"),
        ("DELETE", "/sample-questions", {}, "接口不存在"),
    ):
        with pytest.raises(AssertionError) as error:
            await kb.call(method, path, **options)
        assert str(error.value) == message, (method, path)


@pytest.mark.parametrize(("path", "table", "body", "options"), [
    ("/users", "t_user", {"username": "名", "password": "p", "role": "user"}, {"keyword": "名", "size": 100}),
    ("/sample-questions", "t_sample_question", {"question": "名"}, {"keyword": "名", "size": 100}),
    ("/ingestion/pipelines", "t_ingestion_pipeline", {"name": "名", "nodes": []}, {"keyword": "名", "pageSize": 100}),
    ("/knowledge-base", "t_knowledge_base", {"name": "名", "collectionName": "名"}, {"name": "名", "size": 100}),
], ids=["user", "sample-question", "pipeline", "knowledge-base"])
async def test_deleted_ones_are_gone(kb, path, table, body, options):
    """删除只是做个标记，之后哪里都不该再看到它，同名的能重新建。"""
    mark = f"gone{uuid.uuid4().hex[:8]}"
    body, options = ({key: mark if value == "名" else value for key, value in item.items()} for item in (body, options))
    if table == "t_knowledge_base":
        [[body["embeddingModel"]]] = await kb.rows("SELECT embedding_model FROM t_knowledge_base WHERE id = %s", kb.id)

    async def listed() -> list[str]:
        return [item["id"] for item in (await kb.call("GET", path, params=options))["records"]]

    created = await kb.call("POST", path, json=body)
    id = created["id"] if isinstance(created, dict) else created
    assert await listed() == [id]
    await kb.call("DELETE", f"{path}/{id}")
    assert await kb.rows(f"SELECT deleted FROM {table} WHERE id = %s", id) == [(1,)]
    assert await listed() == []
    with pytest.raises(AssertionError, match="不存在|未找到"):
        await kb.call("PUT", f"{path}/{id}", json=body)
    if table == "t_knowledge_base":  # 等旧数据清理完才能重建，另有用例
        return
    again = await kb.call("POST", path, json=body)
    await kb.call("DELETE", f"{path}/{again['id'] if isinstance(again, dict) else again}")


async def test_a_deleted_user_cannot_log_in(kb):
    body = {"username": f"gone{uuid.uuid4().hex[:8]}", "password": "p", "role": "user"}
    id = await kb.call("POST", "/users", json=body)
    login = await kb.call("POST", "/auth/login", json=body)
    # 没设头像，登录和取自己的信息给的是同一个默认头像
    me = await kb.call("GET", "/user/me", headers={"Authorization": login["token"]})
    assert login["avatar"] == me["avatar"] and me["avatar"].startswith("https://")
    await kb.call("DELETE", f"/users/{id}")
    with pytest.raises(AssertionError, match="用户名或密码错误"):
        await kb.call("POST", "/auth/login", json=body)


@pytest.fixture
async def agents(kb):
    """两个没激活的智能体，和本来激活着的那个。"""
    [[active]] = await kb.rows("SELECT id FROM t_agent_profile WHERE active = 1 AND deleted = 0")
    mark = uuid.uuid4().hex[:8]
    ids = [await kb.call("POST", "/agents", json={"name": f"{mark}{i}"}) for i in range(2)]
    yield active, *ids
    await kb.call("POST", f"/agents/{active}/activate")
    await kb.db.execute("DELETE FROM t_agent_profile WHERE name LIKE %s", (mark + "%",))


ACTIVE = "SELECT id FROM t_agent_profile WHERE active = 1 AND deleted = 0"


async def test_only_one_agent_is_active(kb, agents):
    old, mine, other = agents
    async with kb.db.transaction():  # 别人正在激活另一个，还没提交
        await kb.db.execute("UPDATE t_agent_profile SET active = (id = %s)::int WHERE id IN (%s, %s)", (other, old, other))
        request = asyncio.create_task(kb.call("POST", f"/agents/{mine}/activate"))
        await asyncio.sleep(1)
        assert not request.done()
    await request
    assert await kb.rows(ACTIVE) == [(mine,)]


async def test_an_agent_being_activated_is_not_deleted(kb, agents):
    old, mine, _ = agents
    async with kb.db.transaction():
        await kb.db.execute("UPDATE t_agent_profile SET active = (id = %s)::int WHERE id IN (%s, %s)", (mine, old, mine))
        request = asyncio.create_task(kb.call("DELETE", f"/agents/{mine}"))
        await asyncio.sleep(1)
        assert not request.done()
    with pytest.raises(AssertionError, match="正在激活中"):
        await request
    assert await kb.rows(ACTIVE) == [(mine,)]


async def test_a_name_taken_at_the_same_moment_is_explained(kb, agents):
    """两个人同时用同一个名字，检查时都还看不到对方，最后由数据库拦下。"""
    name = f"撞{uuid.uuid4().hex[:8]}"
    async with kb.db.transaction():
        await kb.db.execute("UPDATE t_agent_profile SET name = %s WHERE id = %s", (name, agents[1]))
        request = asyncio.create_task(kb.call("POST", "/agents", json={"name": name}))
        await asyncio.sleep(1)
        assert not request.done()
    with pytest.raises(AssertionError, match="已经有相同的数据了"):
        await request
    await kb.db.execute("DELETE FROM t_agent_profile WHERE id = %s", (agents[1],))


async def test_term_mappings_are_checked_when_saved(kb):
    body = {"sourceTerm": "旧词", "targetTerm": "新词"}
    for changes, problem in (({"matchType": 5}, "匹配类型"), ({"matchType": 3, "sourceTerm": "(旧"}, "正则"),
                             ({"matchType": 3, "sourceTerm": "旧*"}, "空")):
        with pytest.raises(AssertionError, match=problem):
            await kb.call("POST", "/mappings", json=body | changes)
    id = await kb.call("POST", "/mappings", json=body | {"matchType": 3, "sourceTerm": "旧+词", "enabled": False})
    try:
        # 改类型和改原词分开提交，也要一起检查
        with pytest.raises(AssertionError, match="正则"):
            await kb.call("PUT", f"/mappings/{id}", json={"sourceTerm": "[旧"})
        await kb.call("PUT", f"/mappings/{id}", json={"matchType": 4, "sourceTerm": "[旧"})
    finally:
        await kb.call("DELETE", f"/mappings/{id}")


async def test_smaller_priority_goes_first(kb):
    mark, ids = f"词{uuid.uuid4().hex[:8]}", []
    try:
        for word, priority, kind in (("后", 20, 1), ("先", 10, 4), ("停用", 1, 1)):
            body = {"sourceTerm": mark + word, "targetTerm": word, "priority": priority, "matchType": kind, "enabled": word != "停用"}
            ids.append(await kb.call("POST", "/mappings", json=body))
        async with AsyncConnectionPool(kwargs=load_settings().pg_params, min_size=1, open=False) as pool:
            mappings = await RetrievalRepository(pool).term_mappings()
        assert [item for item in mappings if item[0].startswith(mark)] == [(mark + "先", "先", 4), (mark + "后", "后", 1)]
    finally:
        for id in ids:
            await kb.call("DELETE", f"/mappings/{id}")
