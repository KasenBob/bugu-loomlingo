"""ORM 表结构：账号、样衣、生成记录、套图、知识块、人工标注。

【职责】只描述数据库形状与关系，不放业务规则；状态取值由路由/services 维护。
【被谁调用】auth.py、routes.py、auth_routes.py、services/*、tests/conftest.py
都通过 SQLAlchemy Session 读写这些类。
【关键数据流】路由改对象属性 → commit → 数据库；查询时 relationship 负责
Product ↔ Generation / ProductImage / Annotation 的联表与级联。
【表关系】
users 1—n products（owner_id，删除用户时 SET NULL 保留样衣）
products 1—n generations（删除样衣级联删除文案）
products 1—n product_images（级联删除）
products 1—1 annotations（product_id 唯一）
products.active_generation_id → generations.id（显式“当前版本”，删除时 SET NULL）
【失败回退】数据库约束是最后一道防线：唯一约束冲突由路由翻译成 409，
外键 SET NULL/CASCADE 保证删用户/删样衣后不留下悬空引用。
【六步位置】Product.status 串起第 1–2 步，Generation 串起第 3–5 步，
ProductImage 对应第 6 步，Annotation 是独立的标注/复核分支。
"""
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class User(Base):
    """账号表：登录名唯一，角色决定能调哪些写接口。

    role 取值：admin（管理）/ labeler（标注）/ reviewer（复核）/ user（普通卖家）。
    停用账号用 `is_active=False`，不要删除：历史样衣、标注仍要保留归属。
    """
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(64))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="labeler", server_default="labeler")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Product(Base):
    """样衣（一次内容生产的主对象）。

    status 状态机：draft（刚建）→ recognized（已识别）→ confirmed（属性已确认）；
    annotated 表示已提交人工标注（旁路）；services/workflow.py 为兼容历史数据
    把它视同 confirmed，但它不参与六步主流程的推进。
    active_generation_id 是显式选中的“当前文案版本”：为空时 services/workflow.py
    回退到最新一版；非空但指向别的商品/已删除时视为无效。
    """
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)
    # 品类：bra=文胸（历史数据/默认），women_panty=女裤，men_panty=男裤。
    # 属性字段、尺码列、文案模板、套图模板都按这个值分支；
    # server_default 让老库 ALTER 后已有行自动是 bra。
    garment_type: Mapped[str] = mapped_column(
        String(32), default="bra", server_default="bra"
    )
    owner_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 与 generations.product_id 构成循环外键：Product 指向“当前版本”，
    # Generation 又指回 Product。use_alter=True 让 SQLAlchemy 先建表、
    # 再 ALTER 补外键，否则建表顺序无解。
    active_generation_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "generations.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_products_active_generation_id",
        ),
        nullable=True,
        index=True,
    )

    generations: Mapped[list["Generation"]] = relationship(
        back_populates="product", foreign_keys="Generation.product_id"
    )
    images: Mapped[list["ProductImage"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", order_by="ProductImage.sort_order"
    )
    annotation: Mapped["Annotation | None"] = relationship(back_populates="product", uselist=False)


class Generation(Base):
    """一次“平台 × 语言 × 版本”的文案生成记录。

    content 是当前（可能被人工修改过的）文案；original_content 保留首次生成稿，
    供第 5 步对照。content_confirmed_at 非空表示第 5 步已人工确认；
    compliance_score/compliance_checks 是最近一次服务端合规结论。
    """
    __tablename__ = "generations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    language: Mapped[str] = mapped_column(String(16))
    # variant: stable 稳健 / social 种草 / promo 促销；与 platform、language
    # 一起构成业务上的“一版”，批量生成按这三个维度去重。
    variant: Mapped[str] = mapped_column(String(16), default="stable")
    content: Mapped[dict] = mapped_column(JSONB, default=dict)
    original_content: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    content_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    compliance_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    compliance_checks: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    cost_cny: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    product: Mapped[Product] = relationship(
        back_populates="generations", foreign_keys="Generation.product_id"
    )


class ProductImage(Base):
    """套图/上传图：第 6 步的长图、排序和导出都按 sort_order 读取。

    source=upload 表示用户上传（排序从 0 开始），generated 表示 AI 套图（0–4，
    上传图会被整体后移到 5 之后）；kind 记录图片用途（main/selling/material/size/scene）。
    """
    __tablename__ = "product_images"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    image_url: Mapped[str] = mapped_column(String(500))
    filename: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(20), default="upload", server_default="upload")
    source: Mapped[str] = mapped_column(String(20), default="upload", server_default="upload")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    product: Mapped[Product] = relationship(back_populates="images")


class KnowledgeChunk(Base):
    """RAG 知识块：普宁内衣知识库的切片与 1536 维向量。

    embedding 使用 pgvector 的 vector 类型；检索逻辑在 services/retrieval.py，
    本表只负责存储，不在这里做相似度计算。
    """
    __tablename__ = "knowledge_chunks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    doc_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(32))
    content: Mapped[str] = mapped_column(String(2000))
    source: Mapped[str] = mapped_column(String(200), default="内部知识库 v0.1")
    embedding: Mapped[list[float]] = mapped_column(Vector(1536))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Annotation(Base):
    """人工标注：一个样衣最多一行（product_id 唯一），避免多人各存一份。

    status：draft（草稿）→ submitted（已提交待复核）→ reviewed（通过）；
    rejected（驳回）后再次保存会回到 draft 并清空复核信息。
    labeler_id/reviewer_id 记录账号，labeler/reviewer 记录当时的显示名快照，
    这样用户改名后历史记录仍能还原“当时是谁做的”。
    """
    __tablename__ = "annotations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), unique=True, index=True
    )
    labels: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    labeler: Mapped[str] = mapped_column(String(64))
    labeler_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reviewer: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewer_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    notes: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    product: Mapped[Product] = relationship(back_populates="annotation")
