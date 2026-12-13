"""中文导读
--------
知识库种子数据的覆盖面，以及本地哈希向量的可复现性（确定性、维度、归一化）。
这两点决定 RAG 检索评测是否可信。
"""

from __future__ import annotations

import math

from app.knowledge.seed_data import SEED_DOCS
from app.services.embeddings import EMBEDDING_DIM, embed_text


# 保护知识库覆盖面：至少 12 条，且工艺/面料/尺码/合规/平台/洗护六类都有。
# 为什么：RAG 评测的 27 条 query 依赖这些类目，缺类会直接拉低 hit@4。
def test_seed_docs_cover_core_categories() -> None:
    assert len(SEED_DOCS) >= 12
    categories = {doc["category"] for doc in SEED_DOCS}
    assert {"工艺", "面料", "尺码", "合规", "平台", "洗护"} <= categories


# 保护向量契约：同一文本两次向量完全一致、维度=1536、L2 范数≈1、不同文本向量不同。
# 为什么：向量入库后要能跨进程复现，否则检索结果每次重启都变。
def test_embedding_is_deterministic_and_normalized() -> None:
    first = embed_text("果冻条 支撑 不勒 通勤")
    second = embed_text("果冻条 支撑 不勒 通勤")
    assert first == second
    assert len(first) == EMBEDDING_DIM
    assert math.isclose(math.sqrt(sum(value * value for value in first)), 1.0, rel_tol=1e-6)
    assert embed_text("完全不同的一句话") != first
