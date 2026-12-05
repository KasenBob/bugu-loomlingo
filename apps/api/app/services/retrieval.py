from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import KnowledgeChunk, Product
from app.services.embeddings import embed_text

FIELDS = (
    "category",
    "cup",
    "strap",
    "lace",
    "fabric",
    "craft",
    "style",
    "selling_points",
)


def _product_query(product: Product) -> str:
    parts: list[str] = [product.title, product.sku]
    attributes = product.attributes or {}
    items = attributes.get("items", {}) if isinstance(attributes, dict) else {}
    for key in FIELDS:
        item = items.get(key) if isinstance(items, dict) else None
        if not isinstance(item, dict):
            continue
        value = item.get("value")
        if isinstance(value, list):
            parts.extend(str(part) for part in value)
        elif value is not None:
            parts.append(str(value))
    return " ".join(part for part in parts if part)


def search_knowledge(query: str, limit: int = 4, db: Session | None = None) -> list[dict[str, Any]]:
    if db is None or not query.strip():
        return []

    vector = embed_text(query)
    distance = KnowledgeChunk.embedding.cosine_distance(vector)
    rows = db.execute(
        select(KnowledgeChunk, distance.label("distance"))
        .order_by(distance)
        .limit(max(1, min(limit, 10)))
    ).all()

    results: list[dict[str, Any]] = []
    for chunk, value in rows:
        score = max(0.0, min(1.0, 1.0 - float(value)))
        results.append(
            {
                "code": chunk.id,
                "doc_id": chunk.doc_id,
                "title": chunk.title,
                "category": chunk.category,
                "note": chunk.content,
                "source": chunk.source,
                "score": round(score, 3),
            }
        )
    return results


def retrieve_for_product(
    product: Product,
    limit: int = 4,
    db: Session | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    query = _product_query(product)
    started = time.perf_counter()
    results = search_knowledge(query, limit=limit, db=db)
    latency_ms = int((time.perf_counter() - started) * 1000)
    return results, {
        "query": query,
        "retrieved": len(results),
        "embedding_model": "hash-1536 (demo)",
        "mode": "pgvector-cosine",
        "latency_ms": latency_ms,
    }
