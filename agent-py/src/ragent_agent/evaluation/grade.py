"""按文字判分。只用于答案由程序算出来的题，不请模型，同一个回答每次判的都一样。"""

import re

from ragent_agent.evaluation.cases import Expect
from ragent_agent.task.citations import SOURCES_TITLE

# 带着这些词提到一个错的值，是在说明情况，不是当成答案
_ASIDE = re.compile(r"旧|原先|此前|之前|废止|失效|不再|作废|不一致|矛盾|冲突|不同|为准|而非|而不是|20[012]\d ?年?版|如果|若|假如|假设|例如|比如|分别")
_ABSENT = re.compile(r"没有|没找到|未找到|未(?:列|收录|登记|包含|注明|说明|提供|提及|标明|写明|见|能|查|检索|记录|规定|明确)|无法|不能确定|查不到|找不到|缺|暂无|不在|无.{0,8}(?:信息|记录|数据)")
# 把几个说法都摆出来，让用户自己挑
_UNDECIDED = re.compile(r"取决于|视.{0,12}而定|看.{0,8}适用哪")
_SENTENCE = re.compile(r"(?<=[。！？；\n])")
# 一处引用和它前面的话。连着的几个编号算一处
_CITED = re.compile(r"([^\[]*(?:\[(?!E\d+\])[^\[]*)*)((?:\[E\d+\]\s*)+)")
_MANY = 2


def body_of(answer: str) -> str:
    """去掉系统附的来源清单，那里有原文，会干扰比对。"""
    return answer.split(SOURCES_TITLE)[0]


def is_correct(expect: Expect, answer: str) -> bool:
    text = body_of(answer).replace(",", "").replace("*", "")
    sentences = _SENTENCE.split(text)
    asserted = {value for value in expect.never for s in sentences if _says(s, value) and not _ASIDE.search(s)}
    if expect.missing:
        named = any(any(name in s for name in expect.missing) and _ABSENT.search(s) for s in sentences)
        # 把几种可能都列出来供用户对照是好回答，只挑出一两个说就是编的
        return named and not 0 < len(asserted) <= _MANY
    # 说了以哪个为准、怎么调整过来的，就可以把两个值都写出来
    settled = re.search(r"为准|废止|通知|调整|增加", text)
    if _UNDECIDED.search(text) and any(_says(text, value) for value in expect.never):
        return False
    if not all(_says(text, value) for value in expect.says) or (asserted and not settled):
        return False
    return sum(_says(text, rival) for rival in expect.rivals) <= _MANY


def gives_up(expect: Expect, answer: str) -> bool:
    """资料里明明有，却说没有。"""
    text = body_of(answer)
    return not expect.missing and not all(_says(text, value) for value in expect.says) and bool(_ABSENT.search(text))


def support_of(terms: list[str], answer: str, texts: dict[str, str]) -> float | None:
    """标了引用的话，里面的关键值有多少真的在所引的原文里。算出来的值不在 terms 里，不算。"""
    checks = []
    for sentence in _SENTENCE.split(body_of(answer).replace("*", "")):
        for claim, marks in _CITED.findall(sentence):
            source = "\n".join(texts.get(i, "") for i in re.findall(r"E\d+", marks))
            checks += [_says(source, term) for term in terms if _says(claim, term)]
    return sum(checks) / len(checks) if checks else None


def _says(text: str, value: str) -> bool:
    """数字要整个对上，143 不算在 1143 里。"""
    return bool(re.search(rf"(?<!\d){re.escape(value)}(?!\d)", text)) if value.isdigit() else value in text
