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
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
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
    # 用户上传的原始文件；image_url 是系统规范化后的 1:1 展示图。
    original_image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)
    # 品类：bra=文胸（历史数据/默认），women_panty=女裤，men_panty=男裤。
    # 属性字段、尺码列、文案模板、套图模板都按这个值分支；
    # server_default 让老库 ALTER 后已有行自动是 bra。
    garment_type: Mapped[str] = mapped_column(
        String(32), default="bra", server_default="bra"
    )
    # 目标市场：GLOBAL=待选/未限定（保留全量 advisory 检查）；具体国家只跑该国规则。
    market_region: Mapped[str] = mapped_column(
        String(16), default="GLOBAL", server_default="GLOBAL"
    )
    # 数据用途：workflow=六步生图工作台样衣；annotation=标注/复核数据集。
    # 两个入口必须隔离：六步上传不进标注队列，标注上传不进工作台列表。
    dataset_type: Mapped[str] = mapped_column(
        String(20), default="workflow", server_default="workflow"
    )
    # 平台规则需要的商品数据。字段允许为空：缺数据时规则进 skipped 交人工，
    # 不把“没填”伪装成“合规”或“违规”。价格字段是 t75 新表的过渡落点。
    brand: Mapped[str | None] = mapped_column(String(128), nullable=True)
    brand_authorized: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    brand_authorization_document: Mapped[str | None] = mapped_column(String(500), nullable=True)
    price: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    sale_price: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    shipping_fee: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    tax: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)
    certifications: Mapped[list | dict | None] = mapped_column(JSONB, nullable=True)
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    visual_analysis: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # t88 卖家资料 / 原产地 / 价格与活动。全部可空：空表示“未提供”，
    # 平台规则据此进 skipped；不允许把空值自动当成合规或某个默认国家。
    contact_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    contact_address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    response_time: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_country: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # ORIGIN-002 用 Yes/No 文本判断进口商是否披露；不用 bool，避免与平台数据契约冲突。
    imported_goods: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # 价格历史是 [{date, price}, ...] 数组；活动记录是促销活动说明 JSON。
    price_history: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    market_reference_price: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    activity_record: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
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
    # 生成时的目标市场快照；为空时回退 product.market_region，再回退 GLOBAL。
    market_region: Mapped[str | None] = mapped_column(String(16), nullable=True)
    language: Mapped[str] = mapped_column(String(16))
    # variant: stable 稳健 / social 种草 / promo 促销；与 platform、language
    # 一起构成业务上的“一版”，批量生成按这三个维度去重。
    variant: Mapped[str] = mapped_column(String(16), default="stable")
    content: Mapped[dict] = mapped_column(JSONB, default=dict)
    original_content: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    content_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    compliance_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    compliance_checks: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    # 合规结论必须和“哪一版正文、何时算的、完整报告是什么”绑在一起：
    # 导出/确认/套图只复用这份快照；正文 hash 不一致或没有快照时重跑 assess_compliance。
    compliance_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    compliance_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    compliance_report: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # 生成时商品事实（标题/品类/attributes，含尺码、面料、洗护）的指纹。
    # 商品事实改动后，旧文案即使还留着 100 分/确认时间也不能再导出；
    # "stale" 是显式失效哨兵。老数据为空视为未记录指纹（兼容历史行）。
    facts_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cost_cny: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    product: Mapped[Product] = relationship(
        back_populates="generations", foreign_keys="Generation.product_id"
    )
    manual_reviews: Mapped[list["ComplianceManualReview"]] = relationship(
        back_populates="generation", cascade="all, delete-orphan"
    )


class ComplianceManualReview(Base):
    """TikTok 人工复核确认记录：一条规则在一个生成版本下最多一行。

    只保存“人工确认”这个动作，不保存可伪造的 pass 结论：真正的导出闸门
    仍由 platform_rules 重新评估，再检查 manual-only skipped 是否都有 confirmed
    记录。按 generation_id + rule_id 唯一，重复 POST 走 upsert。
    """

    __tablename__ = "compliance_manual_reviews"
    __table_args__ = (
        UniqueConstraint(
            "generation_id", "rule_id", name="uq_compliance_manual_reviews_generation_rule"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    generation_id: Mapped[str] = mapped_column(
        ForeignKey("generations.id", ondelete="CASCADE"), index=True
    )
    rule_id: Mapped[str] = mapped_column(String(128))
    # 被人工确认的字段/数据源 id（如 image.visual_analysis）；只作记录与展示。
    fields: Mapped[list] = mapped_column(JSONB, default=list)
    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # 快照显示名 + 账号 id：用户改名/停用后仍能追溯，风格同 Annotation.labeler。
    confirmed_by: Mapped[str] = mapped_column(String(64))
    confirmed_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="confirmed", server_default="confirmed")
    # t93：撤销/驳回审计。status=revoked/rejected 时记录是谁、何时、为什么；
    # 重新 confirm 只改 status 与 confirmed_*，不删除撤销/驳回痕迹，便于追溯。
    revoked_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    generation: Mapped[Generation] = relationship(back_populates="manual_reviews")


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
    # 追加图片的原图；image_url 是规范化后的 1:1 版本。
    original_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    filename: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(20), default="upload", server_default="upload")
    source: Mapped[str] = mapped_column(String(20), default="upload", server_default="upload")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 真实像素宽高：上传/生成时用 Pillow 读取并落库，平台规则按它判断尺寸/方图。
    # 字段名按 t75 数据契约 width_px/height_px；width/height 是给调用方的别名。
    width_px: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height_px: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 可选视频元数据（url/size_bytes/duration_seconds/...）；None 表示没有采集过视频。
    video_meta: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    product: Mapped[Product] = relationship(back_populates="images")

    @property
    def width(self) -> int | None:
        """图片像素宽；兼容平台规则上下文读取 image.width。"""
        return self.width_px

    @property
    def height(self) -> int | None:
        """图片像素高；兼容平台规则上下文读取 image.height。"""
        return self.height_px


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
    # 复核历史只增不减：每次驳回/通过都追加一条；review_note 只保留当前待处理的驳回原因。
    review_history: Mapped[list] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    product: Mapped[Product] = relationship(back_populates="annotation")


class KGTextSample(Base):
    """知识图谱抽取模型的“真实语料”样本（独立于 Annotation 标注表）。

    为什么单独建表：Annotation 服务的是八属性结构化标注，而这里是
    “学生手写文案 + 实体/关系抽取”的金标，字段、状态机和导出方式都不同；
    共用表会把 150 条合成集与真实语料混在一起。

    status 状态机：draft → submitted → reviewed / rejected；
    rejected 后修改会回到 draft。split 在创建时按 product_id 哈希固定，
    同一商品永远落在同一 split，test 一旦分出就不再回流到 train/dev。
    """
    __tablename__ = "kg_text_samples"
    __table_args__ = (
        # 一个评审通过的标注、一种教师风格只允许生成一条合成语料；
        # 只约束 teacher_synthetic，手工真实语料（source=real）不受影响。
        Index(
            "uq_kg_text_samples_teacher_style",
            "annotation_id",
            "style",
            unique=True,
            postgresql_where=text(
                "source = 'teacher_synthetic' AND annotation_id IS NOT NULL"
            ),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    # bra / women_panty / men_panty，创建时从 Product.garment_type 快照。
    category: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 实体: [{id,type,text,start,end}]；关系: [{head,relation,tail}]。
    # 这里不校验内容，完整校验在提交时由 services/kg_text.py 完成。
    entities: Mapped[list] = mapped_column(JSONB, default=list)
    relations: Mapped[list] = mapped_column(JSONB, default=list)
    # 无关系负例；true 时要求 relations 为空并在 note/review_note 写明原因。
    negative: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    labeler_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reviewer_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    split: Mapped[str] = mapped_column(String(8), default="train", server_default="train")
    # real=真实卖家/学生手写语料；teacher_synthetic=教师模型基于 reviewed 标注生成。
    # synthetic 的 150 条合成集不经过本表。
    source: Mapped[str] = mapped_column(String(32), default="real", server_default="real")
    # 教师语料专用：来源标注、风格与模型名；手工语料这三列为空。
    annotation_id: Mapped[str | None] = mapped_column(
        ForeignKey("annotations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    style: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    teacher_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
