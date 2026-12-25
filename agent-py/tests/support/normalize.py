"""把每次运行都会变的内容换成占位符，剩下的才拿来逐字比对。"""

import re
from typing import Any

_ID_FIELDS = {"conversationId", "taskId", "messageId", "id"}
_MILLIS_FIELDS = {"startedAt", "endedAt", "durationMs"}
_TIME_FIELDS = {"at", "lastTime", "createTime"}
_TICKET = re.compile(r"TK\d{12}")
# 停止的时机每次差一两片，长的思考和回答只保留“有输出”这件事
_LONG_TEXT = re.compile(r"(?:第\d+句。)+")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?")


def shape_of_time(value: str) -> str:
    """保留格式、去掉数值，格式变了比对时能发现。"""
    return re.sub(r"\d", "0", value)


class Normalizer:
    def __init__(self) -> None:
        self.ids: dict[str, str] = {}

    def collect(self, node: Any) -> None:
        """先扫一遍登记 ID，按首次出现的顺序编号。"""
        if isinstance(node, dict):
            for key, value in node.items():
                if key in _ID_FIELDS and isinstance(value, str) and value.isdigit():
                    self.ids.setdefault(value, f"<id{len(self.ids) + 1}>")
                else:
                    self.collect(value)
        elif isinstance(node, (list, tuple)):
            for item in node:
                self.collect(item)

    def apply(self, node: Any, key: str = "") -> Any:
        if isinstance(node, dict):
            return {k: self.apply(v, k) for k, v in node.items()}
        if isinstance(node, (list, tuple)):
            items = [self.apply(item) for item in node]
            return [item for i, item in enumerate(items) if i == 0 or not _repeats(item, items[i - 1])]
        if key in _MILLIS_FIELDS and isinstance(node, int):
            return "<ms>"
        if isinstance(node, str):
            if key in _TIME_FIELDS:
                return shape_of_time(node)
            if key == "batchId":
                return re.sub(r"^\d+", "<task>", node)
            for raw, placeholder in self.ids.items():
                node = node.replace(raw, placeholder)
            node = _LONG_TEXT.sub("<长回答>", _TICKET.sub("<工单号>", node))
            return _DATE.sub(lambda m: shape_of_time(m.group()), node)
        return node


def _repeats(item: Any, previous: Any) -> bool:
    return item == previous and not isinstance(item, dict) and item[0] == "message" and item[1].get("delta") == "<长回答>"


def normalize(node: Any) -> Any:
    normalizer = Normalizer()
    normalizer.collect(node)
    return normalizer.apply(node)
