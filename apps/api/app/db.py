from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

settings = get_settings()

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db() -> bool:
    with engine.connect() as conn:
        conn.execute(text("select 1"))
    return True


def init_db() -> None:
    """Create the vector extension and tables for local development.

    Production should use Alembic migrations instead of create_all.
    """
    from app import models  # noqa: F401  (register models on Base.metadata)

    with engine.begin() as conn:
        conn.execute(text("create extension if not exists vector"))
    Base.metadata.create_all(bind=engine)
