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

    Existing databases get the ``products.active_generation_id`` column and
    its foreign key through the idempotent DDL below, because
    ``create_all`` never alters an existing table. Production should still use
    Alembic migrations for schema changes.
    """
    from app import models  # noqa: F401  (register models on Base.metadata)

    with engine.begin() as conn:
        conn.execute(text("create extension if not exists vector"))
        # Add the column before create_all: a fresh database has no products
        # table yet, while an existing one must already have the column when
        # the ORM metadata is reconciled below.
        conn.execute(
            text(
                "alter table if exists products "
                "add column if not exists active_generation_id varchar(36)"
            )
        )
        conn.execute(
            text(
                "alter table if exists products "
                "add column if not exists owner_id varchar(36)"
            )
        )
        conn.execute(
            text(
                "alter table if exists generations "
                "add column if not exists compliance_checks jsonb"
            )
        )
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "create index if not exists ix_products_active_generation_id "
                "on products (active_generation_id)"
            )
        )
        conn.execute(
            text(
                "create index if not exists ix_products_owner_id "
                "on products (owner_id)"
            )
        )
        conn.execute(
            text(
                """
                do $$
                begin
                  if not exists (
                    select 1 from pg_constraint
                    where conname = 'fk_products_owner_id'
                      and conrelid = 'products'::regclass
                  ) then
                    alter table products
                      add constraint fk_products_owner_id
                      foreign key (owner_id)
                      references users (id)
                      on delete set null;
                  end if;
                end $$;
                """
            )
        )
        conn.execute(
            text(
                """
                do $$
                begin
                  if not exists (
                    select 1 from pg_constraint
                    where conname = 'fk_products_active_generation_id'
                      and conrelid = 'products'::regclass
                  ) then
                    alter table products
                      add constraint fk_products_active_generation_id
                      foreign key (active_generation_id)
                      references generations (id)
                      on delete set null;
                  end if;
                end $$;
                """
            )
        )
