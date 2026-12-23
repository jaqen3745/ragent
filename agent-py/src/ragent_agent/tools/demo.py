"""演示数据。没有真实业务系统可接，按固定种子生成，同样的条件反复查结果不变。"""

import random


def seeded(*parts: object) -> random.Random:
    return random.Random("|".join(map(str, parts)))


def serial(prefix: str, day) -> str:
    return f"{prefix}-{day:%Y%m%d}-{random.randrange(10000):04d}"
