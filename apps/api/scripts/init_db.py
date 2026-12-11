"""Create the pgvector extension, tables and the first admin account.

Idempotent: existing tables, data and users are left untouched. It only creates
what is missing. `Base.metadata.create_all` does NOT alter existing tables, so
column/constraint changes still need an explicit migration.

Usage (from apps/api, module form so `app` is importable):
    uv run python -m scripts.init_db
    # or, without uv:
    PYTHONPATH=. .venv/bin/python -m scripts.init_db

`python scripts/init_db.py` (file form) fails with ModuleNotFoundError: No module
named 'app' because only the scripts/ directory lands on sys.path.
"""

from __future__ import annotations

from app.auth import ensure_admin
from app.db import SessionLocal, init_db


def main() -> None:
    init_db()
    with SessionLocal() as db:
        ensure_admin(db)
    print("init_db ok: vector extension + tables ensured; admin ensured if absent")


if __name__ == "__main__":
    main()
