"""录下来的结果，改行为时靠它发现连带变化。

有意改了行为要重录：设 RAGENT_RECORD=1 再跑一遍用例，然后看 git diff，确认只变了该变的。
"""

import gzip
import json
import os
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parents[1] / "fixtures"
RECORDING = bool(os.environ.get("RAGENT_RECORD"))


def load(name: str) -> Any:
    data = (FIXTURES / name).read_bytes()
    return json.loads(gzip.decompress(data) if name.endswith(".gz") else data)


def save(name: str, value: Any) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=1) + "\n"
    # 压缩包里不写时间，内容没变文件就不变
    (FIXTURES / name).write_bytes(gzip.compress(text.encode(), mtime=0) if name.endswith(".gz") else text.encode())


def check(name: str, actual: Any, *keys: str) -> None:
    """actual 和文件里 keys 那一项一样。"""
    whole = load(name) if keys or not RECORDING else None
    if not RECORDING:
        for key in keys:
            whole = whole[key]
        assert actual == whole
        return
    if keys:
        target = whole
        for key in keys[:-1]:
            target = target.setdefault(key, {})
        target[keys[-1]] = actual
    save(name, whole if keys else actual)
