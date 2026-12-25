"""数据库连接与会话工厂：SQLAlchemy 2.x + PostgreSQL。

【职责】创建全局 Engine / SessionLocal / Declarative Base；提供 FastAPI 依赖
    `get_db()` 和幂等的本地建表函数 `init_db()`。
【被谁调用】main.py（启动建表、健康检查）、routes.py / auth_routes.py
    （`Depends(get_db)`）、auth.py（当前用户查询）、services 层（接收 Session）。
【关键数据流】请求 → get_db() 创建 Session → 路由/服务读写 ORM 对象 →
    路由显式 commit/rollback → finally 关闭 Session 归还连接池。
【事务边界】get_db 只负责关闭，不自动提交；一个 HTTP 请求通常是一个事务，
    由路由在业务校验全部通过后 commit（文件与数据库一致性见 routes.py）。
【失败回退】数据库连不上时健康检查报 unavailable；init_db 对已存在的库只做
    “加列/加索引/加外键”的幂等 DDL，生产变更仍应使用 Alembic。
【六步位置】所有步骤的持久化底座，本身不含业务规则。"""
from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

settings = get_settings()

# pool_pre_ping 在借出连接前先 ping 一次：数据库重启/连接被中间件掐断时，
# 连接池能自动丢弃坏连接，而不是把第一个请求打成 500。
engine = create_engine(settings.database_url, pool_pre_ping=True)
# autoflush=False：路由经常先改对象、再做校验/查重，自动 flush 会把半成品
# 提前写进事务；显式 commit 才能保证“校验通过才落库”。
# autocommit=False：SQLAlchemy 2.x 默认事务语义，commit/rollback 由路由掌握。
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    """所有 ORM 模型的声明式基类；`Base.metadata` 是建表和测试清库的唯一来源。"""


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：每个请求创建一个 Session，响应结束后必定关闭。

    返回:
        Generator[Session, None, None]：`yield` 给路由使用；不在这里 commit，
        也不吞异常——路由抛错时 SQLAlchemy 会话随 close 回滚未提交事务。
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db() -> bool:
    """执行 `select 1` 验证数据库连接；失败时把异常抛给调用方分类处理。

    返回:
        bool：连接可用返回 True（异常路径不会返回 False）。
    """
    with engine.connect() as conn:
        conn.execute(text("select 1"))
    return True


def ensure_schema() -> None:
    """生产/长期运行环境：通过 Alembic 升级到 head，不在启动时跑全量 DDL。

    首次接触已有库（有 products、没有 alembic_version）时先 stamp head，
    避免把线上已有表当空库重放 initial migration；空库则直接 upgrade head。
    """
    from alembic import command
    from alembic.config import Config

    api_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    with engine.connect() as conn:
        inspector = inspect(conn)
        has_products = inspector.has_table("products")
        has_version = inspector.has_table("alembic_version")
    if has_products and not has_version:
        command.stamp(cfg, "head")
    command.upgrade(cfg, "head")


def init_db() -> None:
    """为本地开发创建 pgvector 扩展、补列/索引/外键，再建缺失的表。

    为什么不用 `create_all` 一把梭：`create_all` 只建新表，**不会修改已存在的表**，
    而线上/本地旧库已经有 products/generations。下面的幂等 DDL 先把新列、
    索引和循环外键补齐，再让 create_all 建剩余表；生产环境仍应使用 Alembic。

    异常:
        数据库不可达、无建表权限或扩展不可用时向上抛出，由启动流程决定是否致命。
    """
# 必须先 import models：ORM 类注册到 Base.metadata 后，create_all 才知道要建哪些表。
    # 放在函数内是为了避免 db.py ↔ models.py 的循环导入。
    from app import models  # noqa: F401  (register models on Base.metadata)

    with engine.begin() as conn:
        # pgvector 扩展提供 vector 类型；KnowledgeChunk.embedding 依赖它。
        # 放在同一个事务里：扩展建失败时不要让后面的表结构半途生效。
        conn.execute(text("create extension if not exists vector"))
        # 先补列再 create_all：新库还没有 products 表，旧库则必须先有列，
        # 后面 Base.metadata 对账（建表/建索引）才不会因缺列失败。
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
                "alter table if exists products "
                "add column if not exists original_image_url varchar(500)"
            )
        )
        conn.execute(
            text(
                "alter table if exists product_images "
                "add column if not exists original_url varchar(500)"
            )
        )
        # 品类列：老库补列时默认 bra，已有文胸数据不需要回填。
        conn.execute(
            text(
                "alter table if exists products "
                "add column if not exists garment_type varchar(32) "
                "not null default 'bra'"
            )
        )
        # t76 地区/数据源字段：旧库补列；没有填过的数据保持 NULL，
        # 平台规则会按 missing 处理并交人工，不会被默认值伪装成“已合规”。
        for statement in (
            (
                "alter table if exists products add column if not exists "
                "market_region varchar(16) not null default 'GLOBAL'"
            ),
            "alter table if exists products add column if not exists brand varchar(128)",
            "alter table if exists products add column if not exists brand_authorized boolean",
            (
                "alter table if exists products add column if not exists "
                "brand_authorization_document varchar(500)"
            ),
            "alter table if exists products add column if not exists price numeric(12,2)",
            "alter table if exists products add column if not exists sale_price numeric(12,2)",
            "alter table if exists products add column if not exists shipping_fee numeric(12,2)",
            "alter table if exists products add column if not exists tax numeric(12,2)",
            "alter table if exists products add column if not exists currency varchar(8)",
            "alter table if exists products add column if not exists certifications jsonb",
            "alter table if exists products add column if not exists ocr_text text",
            "alter table if exists products add column if not exists visual_analysis jsonb",
            # t88 卖家资料 / 原产地 / 价格历史与活动；旧库保留 NULL=未提供。
            "alter table if exists products add column if not exists contact_name varchar(128)",
            "alter table if exists products add column if not exists contact_phone varchar(64)",
            "alter table if exists products add column if not exists contact_email varchar(254)",
            "alter table if exists products add column if not exists contact_address varchar(500)",
            "alter table if exists products add column if not exists response_time varchar(64)",
            "alter table if exists products add column if not exists origin_country varchar(64)",
            "alter table if exists products add column if not exists imported_goods varchar(16)",
            "alter table if exists products add column if not exists price_history jsonb",
            "alter table if exists products add column if not exists market_reference_price numeric(12,2)",
            "alter table if exists products add column if not exists activity_record jsonb",
            (
                "alter table if exists products add column if not exists "
                "dataset_type varchar(20) not null default 'workflow'"
            ),
            "alter table if exists product_images add column if not exists width_px integer",
            "alter table if exists product_images add column if not exists height_px integer",
            "alter table if exists product_images add column if not exists video_meta jsonb",
            "alter table if exists generations add column if not exists market_region varchar(16)",
            # t133：教师语料字段。旧库可能已有 t128 的 kg_text_samples 表，
            # create_all 不会补列，必须先 ALTER；source 从 16 扩到 32。
            "alter table if exists kg_text_samples alter column source type varchar(32)",
            "alter table if exists kg_text_samples add column if not exists style varchar(32)",
            "alter table if exists kg_text_samples add column if not exists annotation_id varchar(36)",
            "alter table if exists kg_text_samples add column if not exists teacher_model varchar(64)",
        ):
            conn.execute(text(statement))
        conn.execute(
            text(
                "alter table if exists generations "
                "add column if not exists compliance_checks jsonb"
            )
        )
        conn.execute(
            text(
                "alter table if exists generations "
                "add column if not exists facts_hash varchar(64)"
            )
        )
        for statement in (
            "alter table if exists generations add column if not exists compliance_content_hash varchar(64)",
            "alter table if exists generations add column if not exists compliance_checked_at timestamptz",
            "alter table if exists generations add column if not exists compliance_report jsonb",
        ):
            conn.execute(text(statement))
        # 旧数据里已有 Annotation 的样衣视为标注数据集，其余默认 workflow；
        # 重复执行幂等，方便本地旧库升级。
        conn.execute(
            text(
                "do $$ begin "
                "if to_regclass('public.products') is not null "
                "and to_regclass('public.annotations') is not null then "
                "update products set dataset_type = 'annotation' "
                "where dataset_type = 'workflow' and id in "
                "(select product_id from annotations); "
                "end if; end $$"
            )
        )
        # t93：人工复核撤销/驳回审计列。新表由 create_all 直接建全；
        # 旧表在这里补列，status 在 004 已存在但用 if not exists 保持幂等。
        for statement in (
            (
                "alter table if exists compliance_manual_reviews "
                "add column if not exists status varchar(20) not null default 'confirmed'"
            ),
            (
                "alter table if exists compliance_manual_reviews "
                "add column if not exists revoked_by varchar(64)"
            ),
            (
                "alter table if exists compliance_manual_reviews "
                "add column if not exists revoked_at timestamptz"
            ),
            (
                "alter table if exists compliance_manual_reviews "
                "add column if not exists review_note varchar(1000)"
            ),
        ):
            conn.execute(text(statement))
# 补完列之后才 create_all：新库会一次建全表，旧库只补缺失的表。
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        # t133：教师语料按 annotation_id + style 唯一（仅 teacher_synthetic），
        # 同时补查询索引和外键；create_all 新建表时这些对象已存在，IF NOT EXISTS 保幂等。
        conn.execute(
            text(
                "create unique index if not exists uq_kg_text_samples_teacher_style "
                "on kg_text_samples (annotation_id, style) "
                "where source = 'teacher_synthetic' and annotation_id is not null"
            )
        )
        conn.execute(
            text(
                "create index if not exists ix_kg_text_samples_style "
                "on kg_text_samples (style)"
            )
        )
        conn.execute(
            text(
                "create index if not exists ix_kg_text_samples_annotation_id "
                "on kg_text_samples (annotation_id)"
            )
        )
        conn.execute(
            text(
                """
                do $$
                begin
                  if to_regclass('public.kg_text_samples') is not null
                     and to_regclass('public.annotations') is not null
                     and not exists (
                       select 1 from pg_constraint
                       where conname = 'fk_kg_text_samples_annotation_id'
                         and conrelid = 'kg_text_samples'::regclass
                     ) then
                    alter table kg_text_samples
                      add constraint fk_kg_text_samples_annotation_id
                      foreign key (annotation_id)
                      references annotations (id)
                      on delete set null;
                  end if;
                end $$;
                """
            )
        )
        conn.execute(
            text(
# 索引单独建：create_all 不会给已存在的表补索引；
# 这两个索引分别服务“按 owner 过滤我的样衣”和“按 active_generation 联查”。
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
                "create index if not exists ix_products_dataset_type "
                "on products (dataset_type)"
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
