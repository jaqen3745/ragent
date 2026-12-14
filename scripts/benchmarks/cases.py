"""Case selection is public. The actual questions and reference answers stay external."""

import ast
import json
import re
import unicodedata

from metrics import read_rows

SINGLE = (
    1,
    2,
    3,
    4,
    5,
    7,
    8,
    9,
    10,
    12,
    13,
    16,
    18,
    20,
    23,
    25,
    28,
    29,
    31,
    32,
    33,
    35,
    36,
    43,
    44,
    45,
    54,
    55,
    56,
    72,
    78,
    82,
    83,
    88,
    98,
    103,
    105,
    108,
    110,
    119,
)
FOLLOWUPS = (1, 5, 10, 12, 28, 36, 44, 56)


def literal(path, field):
    # Legacy inputs are Python literals. Do not import or execute external fixtures.
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == field:
            return ast.literal_eval(node.value)
    raise ValueError(f"{path}: missing {field}")


def load(data):
    questions = {int(row["id"][1:]): row for row in read_rows(data / "questions.jsonl")}
    if (data / "cases.json").exists():
        spec = json.loads((data / "cases.json").read_text(encoding="utf-8"))
        facts = {int(k): v for k, v in spec["facts"].items()}
        followups = spec["followups"]
    else:
        facts = literal(data / "cases.py", "facts")
        followups = literal(data / "cases.py", "followups")
    if set(facts) != set(SINGLE) or tuple(n for _, _, n in followups) != FOLLOWUPS:
        raise ValueError("Unexpected 40+8 question selection")
    for number in SINGLE:
        item = questions[number]
        if not item["question"].strip() or not item["ref"] or not matches(item["answer"], facts[number]):
            raise ValueError(f"Invalid question or fact rule Q{number:03}")
    return questions, facts, followups


def matches(answer, pattern):
    text = unicodedata.normalize("NFKC", answer)
    text = re.sub(r"[\s,，*`]", "", text)
    text = text.translate(str.maketrans("一二三四五六七八九", "123456789"))
    return bool(re.search(r"(?<!\d)(?:" + pattern + r")", text))
