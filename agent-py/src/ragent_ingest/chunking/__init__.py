"""分块。规则和 Java 版一致，已入库的文档重新分块后结果不变。

- 切法由文档结构决定：一个块（段落、表格、列表……）撑得住容忍上限就不切，超了才按目标大小切。
- 两个标题之间算一节，尽量整节放在一起；太小的并进相邻的块。
- 正文保持原貌，章节路径只加到用来算向量的文本里。
"""

from ragent_ingest.chunking.assemble import Chunk, assemble
from ragent_ingest.chunking.budget import Budget
from ragent_ingest.chunking.chunkers import split_block
from ragent_ingest.chunking.draft import Draft
from ragent_ingest.chunking.packer import pack
from ragent_ingest.parsers.blocks import Block, Heading, render
from ragent_ingest.text import has_text, trim

__all__ = ["Budget", "Chunk", "chunk"]


def chunk(blocks: list[Block], budget: Budget) -> list[Chunk]:
    if budget.whole_document:
        text = trim(render(blocks))
        return assemble([Draft(text, sheet=getattr(blocks[0], "sheet", None))]) if has_text(text) else []
    drafts: list[Draft] = []
    outline: list[tuple[int, str]] = []
    for block in blocks:
        if isinstance(block, Heading):
            level = max(1, block.level)
            while outline and outline[-1][0] >= level:
                outline.pop()
            outline.append((level, block.text))
        drafts += split_block(block, tuple(text for _, text in outline), budget)
    return assemble(pack(drafts, budget))
