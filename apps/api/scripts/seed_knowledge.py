"""把内置知识库（12 条知识块）写入 Postgres，供 RAG 检索使用。

用途
----
``app/knowledge/seed_data.py`` 里的 ``SEED_DOCS`` 是演示用“内衣工艺知识库”原文
（工艺/面料/尺码/合规/平台/洗护六类）。本脚本逐条把文本向量化后 upsert 到
``knowledge_chunks`` 表，``GET /api/v1/knowledge/search`` 才有数据可查。

运行命令
--------
    cd apps/api
    uv run python -m scripts.seed_knowledge
    # 或 PYTHONPATH=. .venv/bin/python -m scripts.seed_knowledge

前置环境
--------
- 可连通的 PostgreSQL + pgvector（表里有 ``Vector(1536)`` 列，先跑 init_db 亦可，
  本脚本自己也会 ``create_all`` 兜底）；
- 向量由本地确定性哈希实现（``app.services.embeddings.embed_text``），不需要任何 API Key。

会写哪些文件
------------
不改工作区文件；写数据库表 ``knowledge_chunks``（按 ``doc["id"]`` 逐行覆盖）。

是否可重复执行
--------------
可以，幂等：同一 id 已存在就更新字段与向量，不会产生重复行。

破坏性操作
----------
无删除。重复执行会覆盖同 id 知识块的 title/category/content/source/embedding；
若要恢复原始文本，重新执行即可（数据源就是代码里的 SEED_DOCS）。
"""

from __future__ import annotations

from app.db import Base, SessionLocal, engine
from app.knowledge.seed_data import SEED_DOCS
from app.models import KnowledgeChunk
from app.services.embeddings import embed_text


def main() -> None:
    # create_all 只是兜底：正常流程应先跑 scripts/init_db.py。
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        for doc in SEED_DOCS:
            # 先按主键查，存在则更新、不存在则新建 —— 这样脚本可以反复执行。
            chunk = db.get(KnowledgeChunk, doc["id"])
            if chunk is None:
                chunk = KnowledgeChunk(id=doc["id"])
                db.add(chunk)
            chunk.doc_id = doc["doc_id"]
            chunk.title = doc["title"]
            chunk.category = doc["category"]
            chunk.content = doc["content"]
            chunk.source = doc["source"]
            # 向量化“标题 + 分类 + 正文”，让检索既能命中标题词也能命中正文语义。
            chunk.embedding = embed_text(f"{doc['title']} {doc['category']} {doc['content']}")
        db.commit()
        print(f"seeded {len(SEED_DOCS)} knowledge chunks")


if __name__ == "__main__":
    main()
