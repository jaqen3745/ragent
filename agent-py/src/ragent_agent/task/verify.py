"""另外请模型核对：结论有没有依据，用户问的都答了没有，回答里的引用对不对。

找得到原话只说明没有编造，不说明讲的是同一件事。主 Agent 容易偏向自己的判断，所以换一次不带上下文的调用来看。
用的是主模型：小模型会把算对的判成算错，Agent 就得白绕几步去改。核对不了就当没核对，不能因此卡住整个任务。
"""

import asyncio
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pydantic_ai.messages import ModelRequest, SystemPromptPart, UserPromptPart

from ragent_agent.agent.plain_model import PlainModel
from ragent_agent.knowledge.space import KnowledgeSpace
from ragent_agent.llm.text import load_prompt, strip_code_fence
from ragent_agent.retrieval.types import Chunk
from ragent_agent.task.citations import statements
from ragent_agent.task.ledger import Ledger, closest, quoted
from ragent_agent.task.state import SOLID, Claim, TaskState, Workspace

log = logging.getLogger(__name__)

_CONTEXT_MAX = 1200
_OTHER_MAX = 400
_CLAIMS_MAX = 30
# 找反面依据时，最多看几条结论、一共看几段没看过的
_ANCHORS_MAX = 6
_OTHERS_MAX = 6
_ATTEMPTS = 2
_LINES_MAX = 4
_NUMBER = r"\d+(?:\.\d+)?"
_UNIT = r"\s*[\u4e00-\u9fff/]{0,4}\s*"
_OPERATORS = r"×xX*+＋\-－−/÷"
_FORMULA = re.compile(rf"(?<![\d.])({_NUMBER}(?:{_UNIT}[{_OPERATORS}]\s*{_NUMBER})+){_UNIT}[=＝]\s*({_NUMBER})(?![\d.])")
# 下面几种不验，拿不准就不说它错。一是只截到了半个算式：前面或结果后面还连着运算
_CUT_BEFORE = re.compile(rf"(?:[{_OPERATORS}%％]|[加减乘除扣]|减去|加上|乘以|除以)[ \t]*\Z")
_BULLET = re.compile(r"(?m)^[ \t]*[-*+][ \t]+\Z")
# 只看同一行，下一行开头的“-”是列表符号
_CUT_AFTER = re.compile(r"[ \t]*[\u4e00-\u9fff]{0,4}[ \t]*(?:[×xX*+＋\-－−÷%％]|/[ \t]*\d)")
# 二是数字带着量级或折扣，三是混着两种时间单位，都要换算
_SCALED = re.compile(r"\d\s*[万亿千百折成%％]")
_TAIL_UNIT = re.compile(r"[ \t]*[\u4e00-\u9fff/%％]{0,6}")
_TIME_UNIT = re.compile(r"个月|分钟|小时|星期|[年月周天日秒]")
_SAME_TIME = {"个月": "月", "星期": "周", "日": "天"}
_VERDICTS = ("yes", "partly", "no")


@dataclass(frozen=True)
class ClaimCheck:
    # 依据撑不起来，或者别的资料说法相反。要先处理
    problems: tuple[str, ...] = ()
    # 依据只写了一部分。写回答时注意就行
    partly: tuple[str, ...] = ()


class Verifier:
    def __init__(self, model: PlainModel, space: KnowledgeSpace):
        self._model = model
        self._space = space

    # ---------------------------------------------------------------- 结论
    async def check_claims(self, state: TaskState, ledger: Ledger) -> ClaimCheck:
        """逐条看依据，把结果写回结论上。顺带看别的资料里有没有相反的说法。"""
        claims = [c for c in state.claims.values() if not c.replaced_by and c.verdict == "unchecked" and (c.support or c.based_on)]
        claims = claims[:_CLAIMS_MAX]
        if not claims:
            return ClaimCheck()
        others = await self._similar(claims, ledger)
        material = {
            "claims": [_claim(c, state, ledger) for c in claims],
            "others": [{"document": c.doc_name, "text": c.text[:_OTHER_MAX]} for c in others],
        }
        data = await self._ask("claim-verify", material)
        verdicts = {str(item["id"]): item for item in _items(data, "results") if item.get("verdict") in _VERDICTS}
        problems, partly = [], []
        for claim in claims:
            item = verdicts.get(claim.id, {})
            claim.verdict, reason = item.get("verdict", "unchecked"), str(item.get("reason") or "").strip()
            if wrong := miscalculated(claim.text):
                claim.verdict, reason = "no", f"算错了，{wrong}"
            if claim.verdict == "no":
                problems.append(f"{claim.id} 的依据撑不起它：{reason or '讲的不是同一件事'}")
            elif claim.verdict == "partly":
                partly.append(f"{claim.id} 的依据只写了一部分：{reason or '其余的没有写'}")
        named = {str(c.doc_name): c for c in others}
        for item in _items(data, "clashes"):
            if (chunk := named.get(str(item.get("document")))) and item.get("id") in state.claims:
                labels, _ = ledger.add_passages([chunk])
                problems.append(f"《{chunk.doc_name}》[{labels[chunk.id]}] 和 {item['id']} 说法不同：{item.get('reason') or ''}。"
                                "看清哪个对；分不清就用 contradicts 记下来")
        return ClaimCheck(tuple(problems), tuple(partly))

    async def _similar(self, claims: Sequence[Claim], ledger: Ledger) -> list[Chunk]:
        """别的文档里讲得相近、Agent 还没看过的段落。用入库时算好的向量，不用再调模型。"""
        sources = [ledger.sources[q.source] for c in claims for q in c.support if q.source in ledger.sources]
        anchors = list(dict.fromkeys(s.chunk_id for s in sources if s.chunk_id))[:_ANCHORS_MAX]
        seen = {s.chunk_id for s in ledger.sources.values() if s.text}
        try:
            found = await asyncio.gather(*(self._space.related(chunk_id, 3) for chunk_id in anchors))
        except Exception:
            log.exception("查找相近的段落失败，跳过")
            return []
        unseen = {chunk.id: chunk for group in found for chunk in group if chunk.id not in seen}
        return sorted(unseen.values(), key=lambda chunk: -chunk.score)[:_OTHERS_MAX]

    # ---------------------------------------------------------------- 目标
    async def check_goal(self, workspace: Workspace) -> list[str]:
        """拿用户原话逐点对照，返回还没有结论、也没说明查不到的。"""
        state = workspace.task
        assert state is not None
        standings = state.standings()
        material = {
            "earlier": workspace.said, "request": [state.goal, *state.followups], "constraints": workspace.constraints,
            "findings": [claim.text for claim in state.claims.values() if standings[claim.id] in SOLID],
            "missing": [gap.text for gap in state.gaps.values()],
            "conflicts": [claim.text for claim in state.claims.values() if standings[claim.id] == "有矛盾"],
        }
        data = await self._ask("goal-check", material)
        return [f"用户问的“{item['ask']}”还没有结论。去查清楚；确实查不到的记一条 missing"
                for item in _items(data, "points") if item.get("ask") and item.get("covered") is False]

    # ---------------------------------------------------------------- 回答
    async def find_errors(self, workspace: Workspace, answer: str, cited: Sequence[str]) -> list[str]:
        """写出来的话，和所引原文、和动笔前核对过的结论对不对得上。返回写给用户看的更正。"""
        state, ledger = workspace.task, workspace.ledger
        assert state is not None
        texts = {i: ledger.sources[i].text or "" for i in cited}
        # 算出来的数原文里没有，只能和结论对
        checked = {claim.id: claim.text for claim in state.claims.values() if claim.verdict == "yes" and not claim.replaced_by}
        material = _asked(workspace, answer) | {
            # 先把每句话和原文里最像的几行配成对。只给全文时，故意改错的数只发现一半多，配了对能发现 39/40
            "pairs": [{"said": said, "source": i, "lines": _lines(texts[i], said)}
                      for i, said in statements(answer).items() if i in texts]
                     + [{"said": "".join(closest(answer, text)), "source": i, "lines": [text]} for i, text in checked.items()],
            "sources": [{"id": i, "document": ledger.sources[i].title, "text": text} for i, text in texts.items()]
                       + [{"id": i, "document": "动笔前核对过的结论", "text": text} for i, text in checked.items()],
        }
        data, known = await self._ask("answer-check", material), texts | checked
        # 只有说得出原文怎么写的才算数，免得把对的改错
        errors = [str(item["correction"]).strip() for item in _items(data, "errors")
                  if item.get("correction") and quoted(known.get(str(item.get("source")), ""), str(item.get("quote") or ""))]
        if wrong := miscalculated(answer):
            # 也可能是前面的数抄错了，所以只说算式对不上
            errors.append(f"算式对不上：{wrong}")
        return errors

    async def coverage(self, workspace: Workspace, answer: str) -> str | None:
        """用户要的给出来没有：full 都答了，part 答了一部分，none 没答上来，clash 资料互相矛盾。没核对成为 None。

        和查错分开问，放在一次里会互相干扰。
        """
        given = (await self._ask("coverage-check", _asked(workspace, answer))).get("coverage")
        return given if given in ("full", "part", "none", "clash") else None

    async def _ask(self, prompt: str, material: dict[str, Any]) -> dict[str, Any]:
        request = ModelRequest([
            SystemPromptPart(load_prompt(prompt)), UserPromptPart(json.dumps(material, ensure_ascii=False)),
        ])
        for _ in range(_ATTEMPTS):
            try:
                # 不用供应商的 JSON 模式：实测查错的能力会从 39/40 掉到 29/40
                text = strip_code_fence(await self._model.complete([request], "off", prompt.replace("-", "_")))
                data, _ = json.JSONDecoder().raw_decode(text[max(text.find("{"), 0):])
                return data if isinstance(data, dict) else {}
            except ValueError as e:
                # 偶尔会在文字里夹没转义的引号，再来一次多半就好
                log.warning("核对结果不是 JSON, 哪一步: %s, 原因: %s", prompt, e)
            except Exception as e:  # noqa: BLE001
                log.warning("核对失败，按没核对处理, 哪一步: %s, 原因: %s", prompt, e or type(e).__name__)
                return {}
        return {}


def _asked(workspace: Workspace, answer: str) -> dict[str, Any]:
    state = workspace.task
    assert state is not None
    return {"earlier": workspace.said, "question": "\n".join([state.goal, *state.followups]), "answer": answer}


def _claim(claim: Claim, state: TaskState, ledger: Ledger) -> dict[str, Any]:
    return {
        "id": claim.id, "claim": claim.text,
        "quotes": [
            {"quote": q.quote, "document": ledger.sources[q.source].title, "context": ledger.around(q.source, q.quote, _CONTEXT_MAX)}
            for q in claim.support
        ],
        "premises": [state.claims[i].text for i in claim.based_on],
    }


def _lines(text: str, said: str) -> list[str]:
    """最像的几行。是表格的话带上表头，不然看不出哪一列是什么。"""
    found = closest(text, said, _LINES_MAX)
    header = next((line.strip() for line in text.splitlines() if line.startswith("|")), None)
    return found if header is None or header in found else [header, *found]


def miscalculated(text: str) -> str | None:
    """文字里的四则运算算得对不对，像 1408×6=8448、10 - 3 + 2 = 9。返回正确的等式。

    模型验算不可靠，实测故意改错的只发现一半，所以用代码算。
    """
    text = text.replace(",", "").replace("**", "")
    for found in _FORMULA.finditer(text):
        before, after = text[:found.start()], text[found.end():]
        if (_CUT_BEFORE.search(before) and not _BULLET.search(before)) or _CUT_AFTER.match(after):
            continue
        span = found[0] + _TAIL_UNIT.match(after)[0]
        if _SCALED.search(span) or len({_SAME_TIME.get(unit, unit) for unit in _TIME_UNIT.findall(span)}) > 1:
            continue
        left, right = found[1], float(found[2])
        total = _evaluate(left)
        # 差在四舍五入上的不算
        if total is not None and abs(total - right) >= 1:
            return f"{left.strip()} = {round(total, 2):.15g}"
    return None


def _evaluate(expression: str) -> float | None:
    """先乘除后加减。除数是 0 时没法算。后面不跟数字的斜杠是“元/晚”这种单位，不算运算。"""
    first, *rest = re.findall(rf"{_NUMBER}|[{_OPERATORS}](?=\s*\d)", expression)
    terms = [float(first)]
    for operator, number in zip(rest[::2], rest[1::2]):
        value = float(number)
        if operator in "×xX*":
            terms[-1] *= value
        elif operator in "/÷":
            if not value:
                return None
            terms[-1] /= value
        else:
            terms.append(value if operator in "+＋" else -value)
    return sum(terms)


def _items(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    items = data.get(key)
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
