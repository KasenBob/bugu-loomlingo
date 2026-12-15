"""Shared fixtures for API tests.

These tests talk to a real PostgreSQL database because the routes rely on
JSONB, unique constraints and transaction semantics that SQLite cannot model.
Set ``TEST_DATABASE_URL`` to override the auto-derived ``<db>_test`` database.
When PostgreSQL is not reachable the DB-backed tests are skipped, so the pure
unit suite keeps working on a laptop without Docker.

中文导读（fixture 契约）
----------------------
- 为什么用真 Postgres：路由依赖 JSONB、唯一约束、事务回滚语义，SQLite 模拟不了，
  所以测试连一个独立的 ``<db>_test`` 库（``TEST_DATABASE_URL`` 可覆盖）。
- 库名必须以 ``_test`` 结尾：``_create_database_if_missing()`` 见到非测试库会直接
  ``RuntimeError``，防止误清开发/生产数据；连不上库时整组 DB 测试 ``skip`` 而不是失败。
- ``clean_db``：每个用例前后 ``TRUNCATE ... RESTART IDENTITY CASCADE``，保证用例互不影响。
- ``users`` / ``auth``：预置 admin/labeler/labeler2/reviewer 与 Bearer 头，业务测试直接取用。
- 环境变量在 import ``app`` **之前**写好（模板生成、Mock 识别、临时存储目录、
  独立 Redis db15），避免测试打到真实 Key 或真实上传目录。
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.engine import make_url

_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "").strip()
if not _TEST_DB_URL:
    _base = make_url(
        os.environ.get(
            "DATABASE_URL",
            "postgresql+psycopg://bugu:bugu_dev@127.0.0.1:5432/bugu",
        )
    )
    _TEST_DB_URL = _base.set(database=f"{_base.database or 'bugu'}_test").render_as_string(
        hide_password=False
    )

_STORAGE_DIR = Path(tempfile.mkdtemp(prefix="bugu-api-test-media-"))

# Must be set before any app module is imported (settings are cached).
os.environ["DATABASE_URL"] = _TEST_DB_URL
os.environ["APP_ENV"] = "test"
os.environ["AUTH_SECRET_KEY"] = "test-secret-key-for-api-integration-tests"
os.environ["STORAGE_DIR"] = str(_STORAGE_DIR)
os.environ["CONTENT_MODE"] = "template"
os.environ["VISION_MODE"] = "mock"
os.environ["ALLOW_MOCK_CONFIRM"] = "true"
os.environ["DEEPSEEK_API_KEY"] = ""
os.environ["DASHSCOPE_API_KEY"] = ""
os.environ["REDIS_URL"] = "redis://127.0.0.1:6379/15"


def _create_database_if_missing() -> None:
    """Create the test database when the server is reachable; otherwise skip."""
    url = make_url(_TEST_DB_URL)
    if not (url.database or "").endswith("_test"):
        raise RuntimeError(
            f"refusing to run destructive tests against non-test database {url.database!r}"
        )

    try:
        from app.db import engine

        with engine.connect():
            return
    except Exception:  # noqa: BLE001, S110 - fall through to create the database
        pass

    try:
        import psycopg
        from psycopg import sql

        with psycopg.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=url.password,
            dbname="postgres",
            autocommit=True,
            connect_timeout=3,
        ) as conn:
            exists = conn.execute(
                "select 1 from pg_database where datname = %s", (url.database,)
            ).fetchone()
            if not exists:
                conn.execute(
                    sql.SQL("create database {}").format(sql.Identifier(url.database))
                )
    except Exception as exc:  # noqa: BLE001 - any connection error means skip
        pytest.skip(f"PostgreSQL test database unavailable: {exc}")


@pytest.fixture(scope="session")
def database() -> Iterator[None]:
    _create_database_if_missing()
    from app.db import engine, init_db

    try:
        init_db()
    except Exception as exc:  # noqa: BLE001 - any schema error means skip
        pytest.skip(f"cannot prepare PostgreSQL test schema: {exc}")
    yield
    engine.dispose()


@pytest.fixture
def clean_db(database: None) -> Iterator[None]:
    """Every test starts from empty tables, even after a failed test."""
    from sqlalchemy import text

    from app.db import Base, engine

    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
    yield
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def client(clean_db: None) -> Iterator[Any]:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def users(clean_db: None) -> dict[str, dict[str, Any]]:
    from uuid import uuid4

    from app.auth import create_access_token, hash_password
    from app.db import SessionLocal
    from app.models import User

    password = "secret123"
    specs = [
        ("admin", "管理员", "admin"),
        ("labeler", "标注员", "labeler"),
        ("labeler2", "标注员二", "labeler"),
        ("reviewer", "复核员", "reviewer"),
    ]
    result: dict[str, dict[str, Any]] = {}
    with SessionLocal() as db:
        created: list[tuple[str, User]] = []
        for username, display_name, role in specs:
            user = User(
                id=str(uuid4()),
                username=username,
                display_name=display_name,
                password_hash=hash_password(password),
                role=role,
                is_active=True,
            )
            db.add(user)
            created.append((username, user))
        db.commit()
        for username, user in created:
            db.refresh(user)
            result[username] = {
                "id": user.id,
                "username": user.username,
                "display_name": user.display_name,
                "role": user.role,
                "token": create_access_token(user),
            }
    return result


@pytest.fixture
def auth(users: dict[str, dict[str, Any]]) -> dict[str, dict[str, str]]:
    return {
        name: {"Authorization": f"Bearer {data['token']}"}
        for name, data in users.items()
    }
