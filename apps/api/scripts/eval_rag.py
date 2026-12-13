"""RAG 检索评测：跑 27 条中文问句，算 hit@4 与 MRR，写进评测页读的结果文件。

用途
----
评测“知识库检索”这一环：对每条 query 取 top-4 知识块，看期望的知识块
（``expected`` 编码，如 ``KN-FAB-012``）是否命中、排第几，从而得到
hit@4（命中率）和 MRR（平均倒数排名）。结果文件会被 ``GET /api/v1/eval/summary``
读取，展示在前端 ``/eval`` 看板。

运行命令
--------
    cd apps/api
    uv run python -m scripts.eval_rag
    # 或 PYTHONPATH=. .venv/bin/python -m scripts.eval_rag

前置环境
--------
- 可连通的 PostgreSQL + pgvector，且已执行 ``scripts/seed_knowledge.py``
  （``knowledge_chunks`` 为空时全部 MISS，指标会掉到 0）；
- 向量检索为本地哈希向量 + pgvector 余弦距离，不需要外部 API。

会写哪些文件
------------
覆盖写 ``apps/api/app/eval/rag_results.json``（含每条 query 的 rank/results 明细）。
不改数据库。

是否可重复执行
--------------
可以。每次覆盖同一个 JSON，结果只取决于库里的知识块与检索实现，不累积。

破坏性操作
----------
只覆盖 ``app/eval/rag_results.json`` 这一个评测产物；想回滚需重跑或从 git 恢复。

坑
--
``chunks`` 字段写死 12、``embedding_model`` 写死 ``hash-1536 (demo)``，是当前
种子数据规模与实现的快照；换真 bge-m3 后要同步改这里，否则看板会自相矛盾。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from app.db import SessionLocal
from app.services.retrieval import search_knowledge

# 评测集：每行 =（用户可能怎么问，标准答案落在哪个知识块）。
# 前 12 条是“按主题问”，后 15 条是“买家口语/英文说法”，故意和知识块字面不同，
# 用来验证向量检索是否真的按语义召回，而不是关键字匹配。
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
            # limit=4 与评测口径 hit@4 对齐：前 4 名里出现期望知识块就算命中。
            results = search_knowledge(query, limit=4, db=db)
            codes = [item["code"] for item in results]
            # rank 从 1 开始；不在前 4 名就是 None（未命中）。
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
    # MRR = 所有 query 的 1/rank 的平均（未命中按 0 计），衡量“排得靠不靠前”。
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
    # 结果写到 app/eval/rag_results.json：评测接口直接读这个文件，不现算。
    out = Path(__file__).resolve().parents[1] / "app" / "eval" / "rag_results.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out}; hit@4={result['hit_at_4']} mrr={result['mrr']}")
    for item in details:
        if not item["hit"]:
            print("MISS", item["query"], item["expected"], item["results"])


if __name__ == "__main__":
    main()
