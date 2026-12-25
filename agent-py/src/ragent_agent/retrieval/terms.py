"""术语归一：把用户的叫法换成资料里的叫法，按控制台配置的映射替换，不调模型。"""

import logging
from collections.abc import Iterable

import regex

log = logging.getLogger(__name__)

# 关键词映射的匹配类型，1 是精确匹配，出现就替换。和 Java 的 QueryTermMappingAdminServiceImpl 一致
PREFIX, REGEX, WHOLE_WORD = 2, 3, 4
_TERM_TIMEOUT_SECONDS = 0.05


def normalize_terms(text: str, mappings: Iterable[tuple[str, str, int]]) -> str:
    """按顺序逐条替换，后一条接着前一条的结果。写错的、太慢的正则跳过，不能因为一条配置让用户问不了问题。"""
    for source, target, kind in mappings:
        try:
            # 目标词原样填入，不当成替换模板；空匹配不算
            text = _term_pattern(source, target, kind).sub(
                lambda hit, target=target: target if hit[0] else "", text, timeout=_TERM_TIMEOUT_SECONDS
            )
        except (regex.error, TimeoutError) as e:
            log.warning("跳过关键词映射“%s”: %s", source, e or "匹配超时")
    return text


def _term_pattern(source: str, target: str, kind: int) -> regex.Pattern:
    word = regex.escape(source)
    if kind == REGEX:
        word = f"(?:{source})"
    elif kind == WHOLE_WORD:
        # 不用 \b：它把汉字也当单词的一部分，“用AI写”里的 AI 就匹配不到了
        word = f"(?<![A-Za-z0-9_]){word}(?![A-Za-z0-9_])"
    # 先认目标词：已经是目标词的原样留下，避免“年休”→“年休假”时把“年休假”变成“年休假假”
    either = f"{regex.escape(target)}|{word}"
    return regex.compile(rf"\A(?:{either})" if kind == PREFIX else either)
