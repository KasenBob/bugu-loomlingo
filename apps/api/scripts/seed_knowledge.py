from __future__ import annotations

from app.db import Base, SessionLocal, engine
from app.knowledge.seed_data import SEED_DOCS
from app.models import KnowledgeChunk
from app.services.embeddings import embed_text


def main() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        for doc in SEED_DOCS:
            chunk = db.get(KnowledgeChunk, doc["id"])
            if chunk is None:
                chunk = KnowledgeChunk(id=doc["id"])
                db.add(chunk)
            chunk.doc_id = doc["doc_id"]
            chunk.title = doc["title"]
            chunk.category = doc["category"]
            chunk.content = doc["content"]
            chunk.source = doc["source"]
            chunk.embedding = embed_text(f"{doc['title']} {doc['category']} {doc['content']}")
        db.commit()
        print(f"seeded {len(SEED_DOCS)} knowledge chunks")


if __name__ == "__main__":
    main()
