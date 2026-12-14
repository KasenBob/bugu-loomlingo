"""RAG 检索：pgvector 余弦相似度召回合规/工艺/尺码知识块。

【输入】商品（title + sku + 8 个属性值），或任意查询串；db 会话；limit。
【输出】[{code, doc_id, title, category, note, source, score}]，以及
        {query, retrieved, embedding_model, mode, latency_ms} 的检索元信息。
【外部 API】无。向量由 embeddings.embed_text 本地计算，检索走
        Postgres + pgvector 的 cosine_distance；不依赖外部 embedding 服务。
【失败回退】没有 db 或查询为空直接返回空列表——第 3 步生成文案时
        "没有 RAG 结果"是允许的，不能让检索故障阻塞主流程。
【六步位置】第 3 步「生成内容」前的知识注入：召回结果既写进提示词，
        也作为 sources 展示给卖家，说明"这句话的依据来自哪条知识"。
"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import KnowledgeChunk, Product
from app.services.embeddings import embed_text

# 参与检索的属性字段：与识别/标注的 8 个字段保持一致，
# 少一个字段就少一类召回线索（例如没有 lace 就找不回"蕾丝"相关工艺块）。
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

# 女裤的 8 个字段名不同；用文胸字段拼查询串会漏掉腰型/版型/内裆，
# 检索不到女裤尺码与工艺知识。
WOMEN_FIELDS = (
    "category",
    "waist_type",
    "fit",
    "fabric",
    "craft",
    "style",
    "gusset",
    "selling_points",
)

# 这两条是文胸专属尺码知识；女裤召回后必须过滤，否则 Sources 会显示
# “下胸围/罩杯”，合规建议也可能被带偏。
BRA_ONLY_SIZE_CODES = {"KN-SIZE-003", "KN-SIZE-007"}
# KN-SIZE-011 是裤装尺码块；男裤也不引用，避免来源卡片/片段把女裤口径带进来。
MEN_ONLY_SIZE_CODES = BRA_ONLY_SIZE_CODES | {"KN-SIZE-011"}


# 查询串 = 标题 + SKU + 8 个属性值。不额外拼"内衣"这类通用词：
# 那会让所有商品都召回同一批块，等于没有检索。
def _product_query(product: Product) -> str:
    """
    把商品关键属性拼成检索查询串。

    参数：product —— 商品（读 category/fabric/cup/attributes）。
    返回：str，用空格连接的查询词。
    回退：不抛异常，属性缺失就少几个词（检索退化为更宽泛）。
    流程：第3步 生成内容（RAG 前置）。
    """
    parts: list[str] = [product.title, product.sku]
    attributes = product.attributes or {}
    items = attributes.get("items", {}) if isinstance(attributes, dict) else {}
    fields = (
        WOMEN_FIELDS
        if getattr(product, "garment_type", "bra") in {"women_panty", "men_panty"}
        else FIELDS
    )
    for key in fields:
        item = items.get(key) if isinstance(items, dict) else None
        if not isinstance(item, dict):
            continue
        value = item.get("value")
        if isinstance(value, list):
            parts.extend(str(part) for part in value)
        elif value is not None:
            parts.append(str(value))
    return " ".join(part for part in parts if part)


# 检索主函数：
# - 空查询/无库直接返回 []（调用方无需判空）；
# - 用 cosine_distance 排序，limit 夹在 1~10，防止前端传 1000 把排序拖慢；
# - score 用 1-distance 并夹到 0~1：余弦距离理论范围 0~2，
#   负分只可能来自向量异常，夹住后前端进度条不会出现负值。
def search_knowledge(query: str, limit: int = 4, db: Session | None = None) -> list[dict[str, Any]]:
    """
    用哈希向量在 pgvector 里做余弦检索，返回最相关的知识片段。

    参数：query —— 查询文本；limit —— 最多返回条数（夹在 1~10）；db —— 会话。
    返回：list[dict]：id/title/category/content/source/score（score=1-distance，夹到 0~1）。
    回退：向量由本地哈希函数生成，无外部依赖、不会超时；库为空返回 []。
    流程：第3步 生成内容（把知识库事实写进提示词）。
    """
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


# 面向业务的一层包装：记录实际查询串和耗时一起返回。
# embedding_model / mode 直接写死 "hash-1536 (demo)" / "pgvector-cosine"，
# 是刻意"诚实标注"当前是本地哈希向量，换 bge-m3 时这里同步改即可。
def retrieve_for_product(
    product: Product,
    limit: int = 4,
    db: Session | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    按商品自动检索知识片段，并返回本次检索的元信息。

    参数：product —— 商品；limit —— 条数上限；db —— 会话。
    返回：(results, meta)；meta 含 embedding_model="hash-1536 (demo)"、
          mode="pgvector-cosine" 等，前端据此提示"演示级语义"。
    回退：检索异常时返回空结果 + 元信息，不阻塞生成。
    流程：第3步 生成内容。
    """
    query = _product_query(product)
    started = time.perf_counter()
    is_pants = getattr(product, "garment_type", "bra") in {"women_panty", "men_panty"}
    results = search_knowledge(query, limit=limit + 2 if is_pants else limit, db=db)
    if is_pants:
        # 裤装不引用文胸尺码块（KN-SIZE-003/007 讲的是下胸围/罩杯）；
        # 男裤额外排除 KN-SIZE-011（女裤腰围/臀围块），避免 Sources 带女裤口径。
        excluded = (
            MEN_ONLY_SIZE_CODES
            if getattr(product, "garment_type", "bra") == "men_panty"
            else BRA_ONLY_SIZE_CODES
        )
        results = [item for item in results if item["code"] not in excluded][:limit]
    latency_ms = int((time.perf_counter() - started) * 1000)
    return results, {
        "query": query,
        "retrieved": len(results),
        "embedding_model": "hash-1536 (demo)",
        "mode": "pgvector-cosine",
        "latency_ms": latency_ms,
    }
