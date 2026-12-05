from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app.db import SessionLocal
from app.services.retrieval import search_knowledge

QUERIES = [
    ("果冻条 支撑 不勒", "KN-CRAFT-021"),
    ("无感标签 颈后 刺痒", "KN-CRAFT-008"),
    ("冰丝 面料 透气 克重", "KN-FAB-012"),
    ("蕾丝 网纱 花边", "KN-FAB-018"),
    ("亚洲 尺码 东南亚 换算", "KN-SIZE-003"),
    ("下胸围 罩杯 测量", "KN-SIZE-007"),
    ("成分 百分比 标签", "KN-COMP-001"),
    ("功效 宣称 抗菌 丰胸", "KN-COMP-002"),
    ("原产地 认证 进口商", "KN-COMP-003"),
    ("TikTok 标题 字符 主图", "KN-PLAT-001"),
    ("Shopee 标题 属性 尺码", "KN-PLAT-002"),
    ("洗护 手洗 不可漂白 晾干", "KN-CARE-001"),
    ("替代钢圈 压力 分散", "KN-CRAFT-021"),
    ("tagless 英文 表达", "KN-CRAFT-008"),
    ("锦纶 82 氨纶 18", "KN-FAB-012"),
    ("软蕾丝 扎肤 敏感", "KN-FAB-018"),
    ("S M L 不要只写", "KN-SIZE-003"),
    ("退货 测量 方式", "KN-SIZE-007"),
    ("功效 禁用 词 内衣", "KN-COMP-002"),
    ("平台 规则 以后台为准", "KN-PLAT-001"),
    ("穿紧身衣会不会有痕迹", "KN-FAB-012"),
    ("夏天穿闷不闷", "KN-FAB-012"),
    ("会不会勒", "KN-CRAFT-021"),
    ("敏感肌能穿吗", "KN-CRAFT-008"),
    ("能不能机洗", "KN-CARE-001"),
    ("大胸适合吗", "KN-SIZE-007"),
    ("洗后会不会变形", "KN-CARE-001"),
]


def main() -> None:
    details = []
    with SessionLocal() as db:
        for query, expected in QUERIES:
            results = search_knowledge(query, limit=4, db=db)
            codes = [item["code"] for item in results]
            rank = codes.index(expected) + 1 if expected in codes else None
            details.append(
                {
                    "query": query,
                    "expected": expected,
                    "rank": rank,
                    "hit": rank is not None,
                    "results": codes,
                }
            )

    hits = sum(1 for item in details if item["hit"])
    mrr = sum(1 / item["rank"] for item in details if item["rank"]) / len(details)
    result = {
        "queries": len(details),
        "hit_at_4": round(hits / len(details) * 100, 1),
        "mrr": round(mrr, 3),
        "embedding_model": "hash-1536 (demo)",
        "mode": "pgvector-cosine",
        "chunks": 12,
        "source": "真实检索：pgvector + 本地哈希向量（可替换 bge-m3）",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "details": details,
    }
    out = Path(__file__).resolve().parents[1] / "app" / "eval" / "rag_results.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out}; hit@4={result['hit_at_4']} mrr={result['mrr']}")
    for item in details:
        if not item["hit"]:
            print("MISS", item["query"], item["expected"], item["results"])


if __name__ == "__main__":
    main()
