"""CSV：首行是表头，其余是数据。"""

import csv
import io

from ragent_ingest.parsers.blocks import Block, Table
from ragent_ingest.parsers.encoding import decode
from ragent_ingest.text import has_text

# 默认一格最多 13 万字，超了会报错
csv.field_size_limit(2**31 - 1)


def parse_csv(data: bytes) -> list[Block]:
    rows = [row for row in csv.reader(io.StringIO(decode(data), newline="")) if any(map(has_text, row))]
    if not rows:
        return []
    headers, *rows = rows
    return [Table(headers, [row + [""] * (len(headers) - len(row)) for row in rows])]
