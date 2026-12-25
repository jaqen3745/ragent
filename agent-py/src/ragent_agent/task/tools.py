"""任务自主用到的工具：在知识空间里行动，以及维护自己的认知。

知识类工具看到的每段原文都登记编号。重复的行动不再执行，直接告诉模型上次的结果。
"""

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ToolFailed

from ragent_agent.agent.deps import RunDeps
from ragent_agent.knowledge.repository import Document
from ragent_agent.knowledge.space import READ_MAX, Found, KnowledgeSpace, Range, SearchFailed
from ragent_agent.retrieval.render import render_evidence
from ragent_agent.retrieval.types import Chunk
from ragent_agent.task.review import MEANING
from ragent_agent.task.run import TaskRun
from ragent_agent.task.state import ChangeRejected, Outcome, Resume, StateChange

log = logging.getLogger(__name__)

SEARCH = "search_knowledge"
READ = "read_knowledge"
BROWSE = "browse_knowledge"
RELATED = "related_knowledge"
UPDATE = "update_task"
FINISH = "finish_task"
# 只改工作记忆的工具，内容都在工作记忆里
COGNITION = frozenset({UPDATE, FINISH})

_FAILED = "知识库暂时访问不了，请稍后重试"
_NOT_SEARCHED = "这次没查成，是系统的问题，不代表没有资料。原样再查一次"
_INCOMPLETE = "（有一路查找没成功，结果可能不全，可以原样再查一次）"
_TRY_OTHERS = "没查到不等于没有：换资料里可能用的说法、换关键词、看目录，或扩大范围再试。"
_NOT_FOUND = f"没有找到。{_TRY_OTHERS}"
SEARCH_MAX = 20
# 检索的几种找法，展示行动记录时用
BY_MEANING, BY_WORDS, BY_BOTH = "search_knowledge:meaning", "search_knowledge:words", "search_knowledge:both"
_READ_DEFAULT = 5
_LIST_ALL = 50
_PAGE = 50
_SECTIONS_MAX = 200

type Run = Callable[..., Awaitable[str]]


@dataclass(frozen=True)
class TaskTool:
    name: str
    display_name: str
    description: str
    schema: dict[str, Any]
    run: Run
    # 会读写整个认知状态的，不和同一批的其他工具同时跑
    sequential: bool = False


@dataclass(frozen=True)
class _Seen:
    chunks: Sequence[Chunk] = ()
    rules: Sequence[str] = ()
    # 目录、澄清问题这类不是原文的内容。有原文时接在后面
    text: str = ""
    # 没有原文但也算有收获
    useful: bool = False
    # 没查全的，允许原样再来一次
    complete: bool = True


class TaskTools:
    def __init__(self, space: KnowledgeSpace, *, include_doc_name: bool = True):
        self._space = space
        self._include_doc_name = include_doc_name

    def build(self, search_description: str) -> list[TaskTool]:
        """search_description 是控制台里配的知识库说明，适用范围以它为准。"""
        return [
            TaskTool(SEARCH, "知识库检索", f"{search_description}\n\n{_SEARCH_MORE}", _SEARCH_SCHEMA, self.search),
            TaskTool(READ, "阅读资料", _READ_TEXT, _READ_SCHEMA, self.read),
            TaskTool(BROWSE, "查看知识目录", _BROWSE_TEXT, _BROWSE_SCHEMA, self.browse),
            TaskTool(RELATED, "查找关联资料", _RELATED_TEXT, _RELATED_SCHEMA, self.related),
            TaskTool(UPDATE, "整理任务进展", _UPDATE_TEXT, _UPDATE_SCHEMA, self.update, sequential=True),
            TaskTool(FINISH, "核对完成情况", _FINISH_TEXT, _FINISH_SCHEMA, self.finish, sequential=True),
        ]

    # ---------------------------------------------------------------- 知识空间
    async def search(self, ctx: RunContext[RunDeps], **args: Any) -> str:
        run, query, keywords = _run(ctx), str(args.get("query") or "").strip(), _names(args, "keywords")
        if not query and not keywords:
            raise ToolFailed("query 和 keywords 至少给一个")
        within = await self._range(run, _names(args, "knowledge_bases"), _names(args, "documents"))
        limit = min(_number(args, "limit", 0), SEARCH_MAX) or None

        async def look() -> _Seen:
            try:
                found = await self._space.search(query, keywords, within, limit)
            except SearchFailed:
                raise ToolFailed(_NOT_SEARCHED) from None
            if not found.chunks:
                return _Seen(text=self._nothing(run, found))
            text = "" if found.complete else _INCOMPLETE
            return _Seen(found.chunks, found.rules, text=text, complete=found.complete)

        way = BY_BOTH if query and keywords else BY_MEANING if query else BY_WORDS
        given = {"query": query, "keywords": keywords, "knowledge_bases": args.get("knowledge_bases"),
                 "documents": args.get("documents"), "limit": limit}
        return await self._act(run, SEARCH, way, given, look)

    @staticmethod
    def _nothing(run: TaskRun, found: Found) -> str:
        names = dict.fromkeys(f"{run.ledger.label_document(c.doc_id)}《{c.doc_name}》" for c in found.nearest if c.doc_id)
        return f"没有足够相关的内容。最接近的是{'、'.join(names)}，但多半答不了这个问题。{_TRY_OTHERS}" if names else _NOT_FOUND

    async def read(self, ctx: RunContext[RunDeps], **args: Any) -> str:
        run = _run(ctx)
        count = min(_number(args, "count", _READ_DEFAULT), READ_MAX)
        if passage := args.get("passage"):
            source = run.ledger.sources.get(str(passage).strip())
            if source is None or source.doc_id is None or source.index is None:
                raise ToolFailed(f"没有编号为 {passage} 的原文")
            doc_id, start = source.doc_id, max(source.index - count // 2, 0)
        else:
            doc_id, start = _document(run, _required(args, "document")), _number(args, "start", 1) - 1

        async def look() -> _Seen:
            document = await self._space.document(doc_id)
            if document is None:
                raise ToolFailed("这份文档已经删除或停用")
            chunks = await self._space.read(doc_id, start, count)
            if not chunks:
                return _Seen(text=f"这份文档只有 {document.passages} 段，第 {start + 1} 段往后没有内容")
            last = (chunks[-1].index or 0) + 1
            more = f"，后面还有，接着读用 start={last + 1}" if last < document.passages else "，已经到结尾"
            return _Seen(chunks, text=f"（全文共 {document.passages} 段，这里到第 {last} 段{more}）")

        # 原文可能已经从上下文里清掉了，所以同一处允许重读
        given = {"document": run.ledger.label_document(doc_id), "start": start + 1, "count": count}
        return await self._act(run, READ, READ, given, look, repeatable=True)

    async def browse(self, ctx: RunContext[RunDeps], **args: Any) -> str:
        run = _run(ctx)
        if label := args.get("document"):
            doc_id = _document(run, str(label).strip())
            return await self._act(run, BROWSE, BROWSE, {"document": label}, lambda: self._outline(run, doc_id))
        base, name = args.get("knowledge_base"), args.get("name")
        page = _number(args, "page", 1)
        given = {"knowledge_base": base, "name": name, "page": page if page > 1 else None}
        return await self._act(run, BROWSE, BROWSE, given, lambda: self._catalog(run, base, name, page))

    async def related(self, ctx: RunContext[RunDeps], **args: Any) -> str:
        run, passage = _run(ctx), _required(args, "passage")
        source = run.ledger.sources.get(passage)
        if source is None or source.chunk_id is None:
            raise ToolFailed(f"没有编号为 {passage} 的原文")
        chunk_id = source.chunk_id

        async def look() -> _Seen:
            return _Seen(await self._space.related(chunk_id))

        return await self._act(run, RELATED, RELATED, {"passage": passage}, look)

    async def _act(self, run: TaskRun, tool: str, way: str, args: dict[str, Any], look: Callable[[], Awaitable[_Seen]],
                   *, repeatable: bool = False) -> str:
        move = run.start(tool, way, args)
        if not repeatable and (earlier := run.earlier(move)):
            run.close(move, "repeated")
            if earlier.status == "running":
                return "和同一批里的另一次调用完全一样，没有再执行，看那一次的结果。"
            got = f"当时看到的是 {'、'.join(earlier.sources)}，要看原文用 {READ}" if earlier.sources else "当时没有看到原文"
            return f"和第 {earlier.step} 步做的完全一样，没有再执行。{got}。换个问法、换种找法或换个方向。"
        try:
            seen = await look()
        except ToolFailed:
            run.close(move, "failed")
            raise
        except Exception as e:
            run.close(move, "failed")
            # 返回值会进模型上下文，不能带出内部地址、SQL 之类的细节
            log.exception("知识库工具异常, tool: %s", tool)
            raise ToolFailed(_FAILED) from e
        labels, fresh = run.ledger.add_passages(seen.chunks)
        run.close(move, "done", list(labels.values()), len(fresh) or int(seen.useful))
        if not seen.complete:
            move.signature = ""
        if not seen.chunks:
            return seen.text or _NOT_FOUND
        documents = {c.doc_id: run.ledger.label_document(c.doc_id) for c in seen.chunks if c.doc_id}
        text = render_evidence(seen.chunks, seen.rules, include_doc_name=self._include_doc_name, labels=labels,
                               doc_labels=documents)
        notes = [seen.text] if seen.text else []
        if again := [label for label in labels.values() if label not in fresh]:
            notes.append(f"（其中 {'、'.join(again)} 之前已经看过）" if fresh else "（这些之前都已经看过，没有新内容）")
        if mentioned := await self._mentioned(run, seen.chunks):
            notes.append(f"（原文提到的其他资料，可以直接读：{'、'.join(mentioned)}）")
        return "\n".join([text, *notes])

    async def _mentioned(self, run: TaskRun, chunks: Sequence[Chunk]) -> list[str]:
        """只是个方便，查不出来就不提。"""
        try:
            documents = await self._space.mentioned(chunks)
        except Exception:
            log.exception("查找原文提到的文档失败")
            return []
        return [f"{run.ledger.label_document(d.id)}《{d.name}》" for d in documents]

    async def _outline(self, run: TaskRun, doc_id: str) -> _Seen:
        outline = await self._space.outline(doc_id)
        if outline is None:
            raise ToolFailed("这份文档已经删除或停用")
        document = outline.document
        lines = [f"{run.ledger.label_document(doc_id)}《{document.name}》，属于知识库“{document.base}”，共 {document.passages} 段，{_updated(document)}："]
        lines += [f"{'  ' * (s.level - 1)}- {s.title}（第 {s.index + 1} 段）" for s in outline.sections[:_SECTIONS_MAX]]
        if outline.truncated or len(outline.sections) > _SECTIONS_MAX:
            lines.append("（文档很长，后面的没有列出，可以限定在这份文档里检索）")
        return _Seen(text="\n".join(lines), useful=True)

    async def _catalog(self, run: TaskRun, base: str | None, name: str | None, page: int) -> _Seen:
        bases = await self._space.bases()
        lines = []
        if not base and not name:
            lines = ["知识库：", *(f"- {b.name}，{b.documents} 份文档" + (f"。内容：{'、'.join(b.topics)}" if b.topics else "")
                                for b in bases)]
            if sum(b.documents for b in bases) > _LIST_ALL:
                lines.append("（文档较多，用 knowledge_base 或 name 查看具体有哪些）")
                return _Seen(text="\n".join(lines), useful=True)
        collections = _collections(bases, [base]) if base else None
        documents, total = await self._space.documents(collections, name, limit=_PAGE, offset=(page - 1) * _PAGE)
        if not documents:
            return _Seen(text="\n".join([*lines, "没有符合条件的文档"]))
        lines.append(f"文档，共 {total} 份：")
        lines += [f"- {run.ledger.label_document(d.id)}《{d.name}》，{d.base}，{d.passages} 段，{_updated(d)}" for d in documents]
        if page * _PAGE < total:
            lines.append(f"（还有更多，用 page={page + 1} 看下一页）")
        return _Seen(text="\n".join(lines), useful=True)

    async def _range(self, run: TaskRun, bases: list[str], documents: list[str]) -> Range:
        if documents:
            return Range(doc_ids=tuple(_document(run, label) for label in documents))
        if bases:
            return Range(collections=tuple(_collections(await self._space.bases(), bases)))
        return Range()

    # ---------------------------------------------------------------- 认知
    async def update(self, ctx: RunContext[RunDeps], **args: Any) -> str:
        run = _run(ctx)
        try:
            change = StateChange.model_validate(_without_nulls(args))
        except ValidationError as e:
            raise ToolFailed("格式不对，没有记录：" + "；".join(_explain(error) for error in e.errors())) from e
        resumed = ""
        if change.resume:
            if not run.resume(change.resume):
                raise ToolFailed("没有这个可以接着做的任务，没有记录。去掉 resume 再提交")
            resumed = f"已经接上之前的任务：{run.state.goal}\n"
        try:
            changes = run.change(change)
        except ChangeRejected as e:
            raise ToolFailed(resumed + "这批没有记录，改好后整批重新提交：\n- " + "\n- ".join(e.errors)) from e
        return resumed + ("已记录：\n- " + "\n- ".join(changes) if changes else "已记录，和之前相比没有实质变化")

    async def finish(self, ctx: RunContext[RunDeps], **args: Any) -> str:
        run = _run(ctx)
        try:
            outcome = Outcome(args.get("outcome"))
        except ValueError:
            raise ToolFailed(f"outcome 只能是 {'、'.join(Outcome)}") from None
        problems = await run.finish(outcome, str(args.get("unresolved") or "").strip())
        if problems:
            # 这是正常的核对结果，不算工具失败
            return "现在还不能这样收尾：\n- " + "\n- ".join(problems)
        settled = run.state.outcome or outcome
        lines = [f"可以写回答了，完成情况：{MEANING[settled]}。"]
        if settled is not outcome:
            lines.append(f"（记录支持不了“{MEANING[outcome]}”，按“{MEANING[settled]}”来写，把没解决的说清楚。）")
        lines.append("只写站得住的结论，每条后面标来源编号；推断要说明是推断；有矛盾、没找到、拿不准的如实写出来。")
        return "\n".join(lines)


# ---------------------------------------------------------------- 参数
def _run(ctx: RunContext[RunDeps]) -> TaskRun:
    if ctx.deps.task is None:
        raise ToolFailed("当前没有任务")
    return ctx.deps.task


def _required(args: dict[str, Any], name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolFailed(f"工具参数 {name} 不能为空")
    return value.strip()


def _names(args: dict[str, Any], name: str) -> list[str]:
    value = args.get(name)
    items = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return [item.strip() for item in items if isinstance(item, str) and item.strip()]


def _number(args: dict[str, Any], name: str, default: int) -> int:
    value = args.get(name)
    if value is None or value == "":
        return default
    try:
        return max(int(value), 1)
    except (TypeError, ValueError):
        raise ToolFailed(f"工具参数 {name} 要填正整数") from None


def _document(run: TaskRun, label: str) -> str:
    doc_id = run.ledger.documents.get(label)
    if doc_id is None:
        raise ToolFailed(f"没有编号为 {label} 的文档，用 {BROWSE} 查看有哪些文档")
    return doc_id


def _updated(document: Document) -> str:
    return f"入库更新于 {document.updated}"


def _collections(bases: Sequence[Any], names: Sequence[str]) -> list[str]:
    known = {base.name: base.collection for base in bases}
    if missing := [name for name in names if name not in known]:
        raise ToolFailed(f"没有叫“{'、'.join(missing)}”的知识库，现有：{'、'.join(known) or '无'}")
    return [known[name] for name in names]


def _without_nulls(value: Any) -> Any:
    """模型不想填的字段常常给个 null，当没给处理。"""
    if isinstance(value, dict):
        return {key: _without_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_without_nulls(item) for item in value if item is not None]
    return value


def _explain(error: Any) -> str:
    return f"{'.'.join(map(str, error['loc'])) or '参数'} {error['msg']}"


# ---------------------------------------------------------------- 给模型看的说明
def _object(properties: dict[str, Any], *required: str) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _text(description: str, **more: Any) -> dict[str, Any]:
    return {"type": "string", "description": description, **more}


def _list(items: dict[str, Any], description: str) -> dict[str, Any]:
    return {"type": "array", "items": items, "description": description}


_SEARCH_MORE = """系统按你写的原样查，不改写也不拆分：
- query 按意思找，写成完整的问题或陈述；keywords 找正文里真的出现这些词的段落，填人名、地名、编号、专有名词这类。两个一起给通常最准
- 一次只查一件事。互不依赖的几件事，分成几次同时发起；依赖前一次结果的，等看到结果再查
- 除了查规定本身，也用当事的人名、地名、对象名查一下，看有没有专门针对它的通知或例外
返回的每段原文前面有来源编号，如 [E3]；每份文档有文档编号，如 D2，updated 是它入库更新的日期，不是制度生效的日期。记结论、写回答时用来源编号，继续阅读时用文档编号。
命中只说明相关，不说明正确，也不说明完整。片段不够判断时，用 read_knowledge 读前后文。"""
_SEARCH_SCHEMA = _object({
    "query": _text("要查的一件事，写完整，不用代词"),
    "keywords": _list({"type": "string"}, "正文里应该出现的词，1 到 5 个，越短越容易对上"),
    "knowledge_bases": _list({"type": "string"}, "只在这些知识库里找，填知识库名称"),
    "documents": _list({"type": "string"}, "只在这些文档里找，填文档编号，如 D2"),
    "limit": {"type": "integer", "minimum": 1, "maximum": SEARCH_MAX, "description": "要几段，默认 5。要比较很多份资料时再调大"},
})

_READ_TEXT = """按原文顺序阅读一份文档里连续的几段。用在：片段被截断、条件或例外可能在前后文里、要通读某一节、要重新看清掉了的原文。
给 passage 就读它前后的内容；给 document 就从 start 段开始读。"""
_READ_SCHEMA = _object({
    "passage": _text("来源编号，如 E3，读它的前后文"),
    "document": _text("文档编号，如 D2"),
    "start": {"type": "integer", "minimum": 1, "description": "从第几段开始读，默认 1"},
    "count": {"type": "integer", "minimum": 1, "maximum": READ_MAX, "description": f"读几段，默认 {_READ_DEFAULT}"},
})

_BROWSE_TEXT = """看知识空间里有什么。不带参数列出全部知识库；带 knowledge_base 或 name 列出文档；带 document 看这份文档的目录和每节在第几段。
用在：不知道资料里怎么称呼某件事、检索不到、要确认某类资料有没有收录、要找到该读哪一节。"""
_BROWSE_SCHEMA = _object({
    "document": _text("文档编号，如 D2，看它的目录"),
    "knowledge_base": _text("知识库名称，看里面有哪些文档"),
    "name": _text("按文档名查找，填名字里的一部分"),
    "page": {"type": "integer", "minimum": 1, "description": "第几页，默认 1"},
})

_RELATED_TEXT = """从一段原文出发，找其他文档里讲得相近的内容。用在：核对别的资料是不是同样的说法、有没有新版本或例外规定、顺着一个线索发现还没想到的资料。"""
_RELATED_SCHEMA = _object({"passage": _text("来源编号，如 E3")}, "passage")

_UPDATE_TEXT = """记录或修改你对任务的认识：计划、结论、缺口。任务需要查几处资料、分几步、或有待验证的判断时使用；一次检索就能回答的不用。
有了实质变化再调用，可以和下一步行动一起发起。只提交新增和改动的，没提到的保持不变。编号自己起，S 开头是子目标，C 开头是结论，G 开头是缺口；用已有的编号就是修改它。
结论的状态由系统按依据计算，不用你填：
- 有原话支持：有依据；由站得住的结论推出来：推断；两样都没有：待验证
- 同时有支持和反对，或和另一条结论矛盾：有矛盾
- 只剩反对：已否定；前提被否定或撤回：前提已动摇，要重新判断
quote 照抄原文里的一句，系统会核对，对不上整批不记。"""
_QUOTES = {
    "type": "array",
    "items": _object({"source": _text("来源编号，如 E3"), "quote": _text("原话，照抄")}, "source", "quote"),
}
_UPDATE_SCHEMA = _object({
    "thought": _text("一两句话：新发现说明了什么，原来的判断或计划要不要改，接下来做什么"),
    "understanding": _text("对目标的理解，和用户原话的字面意思有出入、或后来发现理解错了时写"),
    "constraints": _list({"type": "string"}, "用户提出的限制条件，之后一直有效"),
    "lifted": _list({"type": "string"}, "用户改口、不再要求的条件，照抄原来那条"),
    "subgoals": _list(_object({
        "id": _text("S1、S2……"),
        "text": _text("要弄清楚的事"),
        "status": _text("open 进行中，done 完成，dropped 不做了", enum=["open", "done", "dropped"]),
        "after": _list({"type": "string"}, "要等哪些子目标先有结果"),
        "note": _text("完成的结果，或不做的原因"),
    }, "id"), "子目标"),
    "claims": _list(_object({
        "id": _text("C1、C2……"),
        "text": _text("一条具体的陈述，能判断对错。暂时的猜测也写在这里，先不给依据"),
        "subgoal": _text("回答的是哪个子目标"),
        "support": _QUOTES | {"description": "支持它的原话"},
        "against": _QUOTES | {"description": "反驳它的原话"},
        "drop_sources": _list({"type": "string"}, "用错了、要去掉的来源编号"),
        "based_on": _list({"type": "string"}, "由哪些结论推出来的，填结论编号"),
        "conflicts_with": _list({"type": "string"}, "和哪些结论矛盾，填结论编号"),
        "withdrawn": {"type": "boolean", "description": "true 表示撤回这条"},
        "note": _text("适用条件、版本之类的补充"),
    }, "id"), "结论和假设"),
    "gaps": _list(_object({
        "id": _text("G1、G2……"),
        "text": _text("还缺的信息"),
        "status": _text("open 还在找，filled 找到了，unavailable 换过几种找法确实没有",
                        enum=["open", "filled", "unavailable"]),
        "note": _text("在哪里找到的，或怎么找过"),
    }, "id"), "信息缺口"),
    "resume": _text("用户要接着做之前的任务时填：last 上一个问题，unfinished 没做完的那个", enum=[str(which) for which in Resume]),
}, "thought")

_FINISH_TEXT = """用过 update_task 的任务，写最终回答之前调用。系统核对依据和完成情况，对得上才放行，对不上会说明还差什么。
没用过 update_task 的简单问题直接回答，不用调用。"""
_FINISH_SCHEMA = _object({
    "outcome": _text(
        "answered 完整回答；partial 只答了一部分；uncertain 有结论但拿不准；conflicting 资料互相矛盾、查不清；"
        "insufficient 找过了但依据不够；unanswerable 知识库里没有这类信息", enum=[str(outcome) for outcome in Outcome],
    ),
    "unresolved": _text("没解决的是什么、为什么，完整回答时不填"),
}, "outcome")
