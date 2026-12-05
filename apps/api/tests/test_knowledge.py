from __future__ import annotations

import math

from app.knowledge.seed_data import SEED_DOCS
from app.services.embeddings import EMBEDDING_DIM, embed_text


def test_seed_docs_cover_core_categories() -> None:
    assert len(SEED_DOCS) >= 12
    categories = {doc["category"] for doc in SEED_DOCS}
    assert {"工艺", "面料", "尺码", "合规", "平台", "洗护"} <= categories


def test_embedding_is_deterministic_and_normalized() -> None:
    first = embed_text("果冻条 支撑 不勒 通勤")
    second = embed_text("果冻条 支撑 不勒 通勤")
    assert first == second
    assert len(first) == EMBEDDING_DIM
    assert math.isclose(math.sqrt(sum(value * value for value in first)), 1.0, rel_tol=1e-6)
    assert embed_text("完全不同的一句话") != first
