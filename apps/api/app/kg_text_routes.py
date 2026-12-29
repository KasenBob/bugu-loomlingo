"""知识图谱抽取语料 API（t128）：独立于 Annotation 的文本标注/复核链路。

【职责】
- 从商品创建“真实语料”草稿，保存 text/entities/relations/negative；
- 提交时做 ontology + offset + 关系校验，复核后进入 reviewed；
- 只把 reviewed 样本导出为 JSONL：train/dev 进训练文件，test 单独冻结。

【权限矩阵】
admin：全部读写 + 导出 + 删除任意状态语料（删除 reviewed 会记录审计日志）；
labeler：自己样本的创建/修改/提交 + 只能删除自己的 draft/rejected；
reviewer：仅 submitted/reviewed 的查看与复核（不能自审），无删除权限。
删除是物理删除，只删 KGTextSample，不级联 Product/Annotation/图片或其他语料。
与 routes.py 的标注接口分开，不改 Annotation 表，也不影响 150 条合成集。
"""
from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.auth import require_roles
from app.config import get_settings
from app.db import get_db
from app.models import Annotation, KGTextSample, Product, User
from app.schemas import (
    BatchDeleteFailure,
    BatchDeleteOut,
    BatchDeleteRequest,
    KGGenerateCorpusFailure,
    KGGenerateCorpusOut,
    KGGenerateCorpusRequest,
    KGTextSampleCreate,
    KGTextSampleList,
    KGTextSampleOut,
    KGTextSampleReview,
    KGTextSampleStats,
    KGTextSampleUpdate,
)
from app.services import kg_teacher
from app.services.kg_teacher import TeacherCorpusError, TeacherInputError, build_facts
from app.services.kg_text import (
    ALLOWED_CATEGORIES,
    SPLITS,
    split_for_product,
    validate_for_submit,
)

router = APIRouter(prefix="/api/v1")
logger = logging.getLogger(__name__)

# 队列/详情的可见范围：
# - admin 全部；labeler 只看自己创建的；reviewer 只看 submitted/reviewed。
# 复核员不能看到草稿/驳回，避免未完成标注提前进入评审视野。
_REVIEWER_VISIBLE = ("submitted", "reviewed")
_SPLIT_RULE = "sha256(product_id) modulo 10: 0-6 train / 7-8 dev / 9 test"


def _can_view(sample: KGTextSample, user: User) -> bool:
    """判断当前账号是否可查看该样本（列表口径与详情共用）。"""
    if user.role == "admin":
        return True
    if user.role == "labeler":
        return sample.labeler_id == user.id
    if user.role == "reviewer":
        return sample.status in _REVIEWER_VISIBLE
    return False


def _scope_query(db: Session, user: User):
    """返回按角色限定后的 KGTextSample 查询（统计与队列共用）。"""
    query = db.query(KGTextSample)
    if user.role == "labeler":
        query = query.filter(KGTextSample.labeler_id == user.id)
    elif user.role == "reviewer":
        query = query.filter(KGTextSample.status.in_(_REVIEWER_VISIBLE))
    return query


def _load_sample(
    sample_id: str, db: Session, user: User, *, for_update: bool = False
) -> KGTextSample:
    """查样本并做可见性判断：不存在 404，存在但不可见 403。

    ``for_update=True`` 用于复核：在同一事务里锁住样本行，避免两个复核员
    同时看到 submitted 后互相覆盖结果（PostgreSQL READ COMMITTED 下，后到的
    事务会等待并读到已提交的最新状态，再返回 409）。
    """
    query = db.query(KGTextSample).filter(KGTextSample.id == sample_id)
    if for_update:
        query = query.with_for_update()
    sample = query.one_or_none()
    if sample is None:
        raise HTTPException(status_code=404, detail="语料样本不存在")
    if not _can_view(sample, user):
        raise HTTPException(status_code=403, detail="没有权限访问该语料样本")
    return sample


def _assert_can_edit(sample: KGTextSample, user: User) -> None:
    """修改/提交的归属校验：管理员可代操作，标注员只能改自己的。"""
    if user.role != "admin" and sample.labeler_id != user.id:
        raise HTTPException(status_code=403, detail="只能操作自己的语料样本")


def _user_names(db: Session, user_id: str | None) -> tuple[str | None, str | None]:
    """把账号 id 转成 (username, display_name)；账号已删除时返回空。"""
    if not user_id:
        return None, None
    user = db.get(User, user_id)
    if user is None:
        return None, None
    return user.username, user.display_name


def _out(sample: KGTextSample, db: Session) -> KGTextSampleOut:
    """ORM → 响应：补齐标注员/复核员用户名、显示名和商品摘要。"""
    payload = KGTextSampleOut.model_validate(sample)
    labeler_username, labeler_name = _user_names(db, sample.labeler_id)
    reviewer_username, reviewer_name = _user_names(db, sample.reviewer_id)
    product = db.get(Product, sample.product_id)
    return payload.model_copy(
        update={
            "labeler_username": labeler_username,
            "labeler_display_name": labeler_name,
            "reviewer_username": reviewer_username,
            "reviewer_display_name": reviewer_name,
            "product_title": product.title if product else None,
            "product_sku": product.sku if product else None,
            "product_image_url": product.image_url if product else None,
        }
    )


def _out_many(samples: list[KGTextSample], db: Session) -> list[KGTextSampleOut]:
    """批量组装语料响应，避免列表接口逐条查用户和商品。"""
    if not samples:
        return []
    user_ids = {x for s in samples for x in (s.labeler_id, s.reviewer_id) if x}
    product_ids = {s.product_id for s in samples}
    users = (
        {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()}
        if user_ids
        else {}
    )
    products = (
        {p.id: p for p in db.query(Product).filter(Product.id.in_(product_ids)).all()}
        if product_ids
        else {}
    )
    items: list[KGTextSampleOut] = []
    for sample in samples:
        payload = KGTextSampleOut.model_validate(sample)
        labeler = users.get(sample.labeler_id or "")
        reviewer = users.get(sample.reviewer_id or "")
        product = products.get(sample.product_id)
        items.append(
            payload.model_copy(
                update={
                    "labeler_username": labeler.username if labeler else None,
                    "labeler_display_name": labeler.display_name if labeler else None,
                    "reviewer_username": reviewer.username if reviewer else None,
                    "reviewer_display_name": reviewer.display_name if reviewer else None,
                    "product_title": product.title if product else None,
                    "product_sku": product.sku if product else None,
                    "product_image_url": product.image_url if product else None,
                }
            )
        )
    return items


def _counts(rows: list[tuple[str]]) -> dict[str, int]:
    """把状态行统计成 total/draft/submitted/reviewed/rejected 五元组。"""
    counts = {"draft": 0, "submitted": 0, "reviewed": 0, "rejected": 0}
    for (status,) in rows:
        if status in counts:
            counts[status] += 1
    counts["total"] = sum(counts.values())
    return counts


@router.post("/kg-text-samples", response_model=KGTextSampleOut, status_code=201)
def create_kg_text_sample(
    payload: KGTextSampleCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler")),
) -> KGTextSampleOut:
    """从标注样衣创建语料草稿；类别从商品品类快照，split 按 product_id 固定。

    权限：admin 可创建任意标注样衣的语料；labeler 若商品有 owner_id 只能用
    自己的商品；同时按 `GET /annotations/{product_id}` 的口径检查标注归属：
    已有 annotation 且 labeler_id 非空、不等于当前用户时 403；尚未标注
    （没有 annotation 行）或历史无 labeler_id 的样本仍可创建。
    只有 dataset_type=annotation 的标注样衣可以进入语料库；六步流程样衣
    dataset_type=workflow 返回 422。商品品类不是三种内衣品类时 422。
    """
    product = db.get(Product, payload.product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="样衣不存在")
    if user.role == "labeler" and product.owner_id and product.owner_id != user.id:
        raise HTTPException(status_code=403, detail="没有权限为该样衣创建语料")
    if product.dataset_type != "annotation":
        raise HTTPException(
            status_code=422,
            detail="语料来源必须是标注样衣，不是六步流程样衣",
        )
    if user.role == "labeler":
        annotation = (
            db.query(Annotation).filter(Annotation.product_id == product.id).one_or_none()
        )
        # 与 GET /annotations/{product_id} 保持同一归属口径：有 labeler_id 且
        # 不是自己时视为“他人样衣”；未标注行（annotation is None）仍允许，
        # 这样 labeler 可以先建语料草稿，再进入标注流程。
        if (
            annotation is not None
            and annotation.labeler_id is not None
            and annotation.labeler_id != user.id
        ):
            raise HTTPException(
                status_code=403,
                detail="只能为自己可标注的标注样衣创建语料",
            )
    if product.garment_type not in ALLOWED_CATEGORIES:
        raise HTTPException(status_code=422, detail="该商品品类不适用于知识图谱语料")
    sample = KGTextSample(
        id=str(uuid4()),
        product_id=product.id,
        category=product.garment_type,
        text=payload.text or "",
        entities=[],
        relations=[],
        negative=False,
        note=payload.note,
        status="draft",
        labeler_id=user.id,
        split=split_for_product(product.id),
        source="real",
    )
    db.add(sample)
    db.commit()
    db.refresh(sample)
    return _out(sample, db)


@router.get("/kg-text-samples", response_model=KGTextSampleList)
def list_kg_text_samples(
    status: str = "all",
    annotation_id: str | None = None,
    source: str | None = None,
    style: str | None = None,
    limit: int = 200,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler", "reviewer")),
) -> KGTextSampleList:
    """语料队列 + 可见范围统计。

    status:
      - all：全部可见；
      - pending：标注员/admin 为 draft+rejected，reviewer 为 submitted；
      - draft/submitted/reviewed/rejected：精确过滤。
    reviewer 只可见 submitted/reviewed；过滤 draft/rejected 时返回空列表。
    limit 默认 200、夹在 1..500：前端分页可继续加载超过 200 条；统计始终
    按可见范围全量计算，不随 limit 变化。
    """
    visibility = _scope_query(db, user)
    # 统计不随 status 过滤变化，避免列表筛选后“总数”跳变。
    stats = _counts(visibility.with_entities(KGTextSample.status).all())
    query = visibility
    if annotation_id:
        query = query.filter(KGTextSample.annotation_id == annotation_id)
    if source:
        query = query.filter(KGTextSample.source == source)
    if style:
        query = query.filter(KGTextSample.style == style)

    if status == "pending":
        if user.role == "reviewer":
            query = query.filter(KGTextSample.status == "submitted")
        else:
            query = query.filter(KGTextSample.status.in_(("draft", "rejected")))
    elif status in {"draft", "submitted", "reviewed", "rejected"}:
        query = query.filter(KGTextSample.status == status)
    elif status != "all":
        raise HTTPException(status_code=422, detail="status 取值不合法")

    rows = (
        query.order_by(KGTextSample.updated_at.desc(), KGTextSample.created_at.desc())
        .limit(max(1, min(limit, 500)))
        .all()
    )
    items = _out_many(rows, db)
    return KGTextSampleList(
        items=items,
        stats=KGTextSampleStats(**stats),
        **stats,
    )


@router.post(
    "/annotations/{annotation_id}/generate-corpus",
    response_model=KGGenerateCorpusOut,
)
def generate_corpus_from_annotation(
    annotation_id: str,
    payload: KGGenerateCorpusRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler")),
) -> KGGenerateCorpusOut:
    """从 reviewed 标注生成教师语料草稿（最多三种风格）。

    - 只允许 admin/labeler，reviewer/user 403；标注不存在 404；
    - 只接受 status=reviewed，未复核 422；
    - 事实不足 422；单风格 LLM/校验失败只记 failed/warning，不写该风格；
    - force=false 已有风格跳过，force=true 覆盖同 (annotation_id, style)；
    - 全部请求风格都失败且一条也没生成 → 502，事务回滚不写库。
    """
    annotation = db.get(Annotation, annotation_id)
    if annotation is None:
        raise HTTPException(status_code=404, detail="标注不存在")
    if annotation.status != "reviewed":
        raise HTTPException(status_code=422, detail="只有已复核（reviewed）的标注可以生成语料")
    product = db.get(Product, annotation.product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="标注关联的样衣不存在")
    if product.garment_type not in {"bra", "women_panty", "men_panty"}:
        raise HTTPException(status_code=422, detail="该商品品类不适用于知识图谱语料")
    try:
        facts = build_facts(annotation.labels or {}, product.garment_type)
    except TeacherInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    existing_rows = (
        db.query(KGTextSample)
        .filter(
            KGTextSample.annotation_id == annotation.id,
            KGTextSample.source == "teacher_synthetic",
        )
        .all()
    )
    existing = {row.style: row for row in existing_rows if row.style}
    created: list[KGTextSample] = []
    warnings: list[str] = []
    failed: list[KGGenerateCorpusFailure] = []

    for style in payload.styles:
        row = existing.get(style)
        if row is not None and not payload.force:
            warnings.append(f"{style} 已存在，已跳过；force=true 可覆盖")
            continue
        try:
            text, entities, relations, model = kg_teacher.generate_for_style(
                style, facts, garment_type=product.garment_type
            )
        except TeacherCorpusError as exc:
            reason = str(exc)
            failed.append(KGGenerateCorpusFailure(style=style, reason=reason))
            warnings.append(f"{style} 生成失败：{reason}")
            continue

        if row is None:
            row = KGTextSample(
                id=str(uuid4()),
                product_id=product.id,
                category=product.garment_type,
                text=text,
                entities=entities,
                relations=relations,
                negative=False,
                note=f"教师模型依据标注 {annotation.id} 生成",
                status="draft",
                labeler_id=user.id,
                split=split_for_product(product.id),
                source="teacher_synthetic",
                annotation_id=annotation.id,
                style=style,
                teacher_model=model,
            )
            db.add(row)
        else:
            # force=true：覆盖同一草稿并重置复核状态，保留原 id 与 split。
            row.text = text
            row.entities = entities
            row.relations = relations
            row.negative = False
            row.note = f"教师模型依据标注 {annotation.id} 重新生成"
            row.status = "draft"
            row.labeler_id = user.id
            row.reviewer_id = None
            row.review_note = None
            row.reviewed_at = None
            row.teacher_model = model
            row.split = split_for_product(product.id)
        created.append(row)

    if not created and failed:
        db.rollback()
        raise HTTPException(
            status_code=502,
            detail="教师模型生成失败，未写入任何语料：" + "；".join(
                f"{item.style}: {item.reason}" for item in failed
            ),
        )
    if created:
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
        for row in created:
            db.refresh(row)
    return KGGenerateCorpusOut(
        annotation_id=annotation.id,
        created=[_out(row, db) for row in created],
        created_count=len(created),
        warnings=warnings,
        failed=failed,
    )


def _reviewed_samples(db: Session) -> list[KGTextSample]:
    """只取 reviewed 语料，按 split/product/id 稳定排序，供 JSON 与 ZIP 导出共用。"""
    return (
        db.query(KGTextSample)
        .filter(KGTextSample.status == "reviewed")
        .order_by(KGTextSample.split, KGTextSample.product_id, KGTextSample.id)
        .all()
    )


def _group_by_split(
    samples: list[KGTextSample],
) -> dict[str, list[KGTextSample]]:
    """把 reviewed 样本按固定 split 分组；JSONL 与 manifest 统计共用同一份分组。"""
    grouped: dict[str, list[KGTextSample]] = {split: [] for split in SPLITS}
    for sample in samples:
        grouped.setdefault(sample.split, []).append(sample)
    return grouped


def _jsonl_text(db: Session, samples: list[KGTextSample]) -> str:
    """一条 reviewed 语料一行 JSON；序列化字段与列表接口的 _out 保持一致。"""
    return "".join(
        json.dumps(_out(sample, db).model_dump(mode="json"), ensure_ascii=False) + "\n"
        for sample in samples
    )


def _manifest_payload(
    now: datetime,
    grouped: dict[str, list[KGTextSample]],
    files: dict[str, str],
) -> dict:
    """生成导出 manifest；files 由调用方决定绝对路径（落盘版）或 zip 相对路径。"""
    counts = {split: len(grouped[split]) for split in SPLITS}
    total = sum(counts.values())
    counts["total"] = total
    return {
        "exported_at": now.isoformat(),
        "counts": counts,
        "total": total,
        "training_total": counts["train"] + counts["dev"],
        "test_frozen": True,
        "split_rule": _SPLIT_RULE,
        "files": files,
    }


@router.post("/kg-text-samples/export/download")
def download_kg_text_samples(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
) -> Response:
    """管理员下载训练包 ZIP；只在内存中打包，不写生产临时目录。

    复用 reviewed 过滤与固定 split：train.jsonl、dev.jsonl、frozen/test.jsonl
    和 manifest.json 四个文件。manifest 的 files 是 zip 内相对路径，避免把
    服务器 storage 绝对路径带进下载包。没有任何 reviewed 语料时 422。
    """
    samples = _reviewed_samples(db)
    if not samples:
        raise HTTPException(status_code=422, detail="暂无可导出的已复核语料")
    grouped = _group_by_split(samples)
    now = datetime.now(UTC)
    files = {
        "train": "train.jsonl",
        "dev": "dev.jsonl",
        "test": "frozen/test.jsonl",
    }
    manifest = _manifest_payload(now, grouped, files)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for split, relative_path in files.items():
            archive.writestr(relative_path, _jsonl_text(db, grouped[split]).encode("utf-8"))
        archive.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        )
    filename = f"kg-export-{now.strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/kg-text-samples/export")
def export_kg_text_samples(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
) -> dict:
    """导出 reviewed 语料到 storage/kg_text/export/<时间戳>/。

    只导出 status=reviewed；按创建时固定 split 写文件：
      - train.jsonl / dev.jsonl 供训练；
      - frozen/test.jsonl 是冻结测试集，绝不混入 train/dev（同一商品同 split）；
      - manifest.json 记录条数、文件、test_frozen 和导出时间。
    返回 output_dir（相对 storage）、path（绝对）、files（绝对路径）、counts。
    """
    grouped = _group_by_split(_reviewed_samples(db))
    now = datetime.now(UTC)
    # 导出目录必须在公开 media 之外：Nginx 只暴露 /data/uploads，
    # 若写到 uploads/kg_text/export，任何人可拼 URL 下载已复核语料。
    storage = Path(get_settings().storage_dir)
    private_root = storage.parent / "exports"
    relative_dir = Path("kg_text") / now.strftime("%Y%m%d-%H%M%S-%f")
    export_dir = private_root / relative_dir
    frozen_dir = export_dir / "frozen"
    frozen_dir.mkdir(parents=True, exist_ok=True)

    paths = {
        "train": export_dir / "train.jsonl",
        "dev": export_dir / "dev.jsonl",
        "test": frozen_dir / "test.jsonl",
    }
    for split, path in paths.items():
        with path.open("w", encoding="utf-8") as handle:
            handle.write(_jsonl_text(db, grouped[split]))
    manifest = _manifest_payload(
        now,
        grouped,
        {split: str(path) for split, path in paths.items()},
    )
    (export_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {
        "output_dir": str(relative_dir),
        "path": str(export_dir),
        **manifest,
    }


@router.get("/kg-text-samples/{sample_id}", response_model=KGTextSampleOut)
def get_kg_text_sample(
    sample_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler", "reviewer")),
) -> KGTextSampleOut:
    """语料详情；可见范围与队列一致，不可见 403。"""
    return _out(_load_sample(sample_id, db, user), db)


@router.patch("/kg-text-samples/{sample_id}", response_model=KGTextSampleOut)
def update_kg_text_sample(
    sample_id: str,
    payload: KGTextSampleUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler")),
) -> KGTextSampleOut:
    """保存草稿（仅 draft/rejected，仅 labeler/admin 且只能改自己的）。

    草稿允许半成品，不在这里校验 offset/ontology；提交时才统一校验。
    rejected 的样本再次保存会回到 draft，并清空上一轮复核信息。
    """
    sample = _load_sample(sample_id, db, user, for_update=True)
    _assert_can_edit(sample, user)
    if sample.status not in {"draft", "rejected"}:
        raise HTTPException(status_code=409, detail="已提交或已复核的样本不能直接修改")
    data = payload.model_dump(exclude_unset=True)
    if "text" in data:
        sample.text = data["text"] or ""
    if "entities" in data:
        sample.entities = [item.model_dump() for item in (payload.entities or [])]
    if "relations" in data:
        sample.relations = [item.model_dump() for item in (payload.relations or [])]
    if "negative" in data and data["negative"] is not None:
        sample.negative = bool(data["negative"])
    if "note" in data:
        sample.note = data["note"]
    if sample.status == "rejected":
        sample.status = "draft"
        sample.reviewer_id = None
        sample.review_note = None
        sample.reviewed_at = None
    db.commit()
    db.refresh(sample)
    return _out(sample, db)


@router.post("/kg-text-samples/{sample_id}/submit", response_model=KGTextSampleOut)
def submit_kg_text_sample(
    sample_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler")),
) -> KGTextSampleOut:
    """提交语料进入复核；校验长度/offset/重叠/ontology/关系/负例备注。

    校验失败 422（中文错误列表用“；”拼接），状态不对 409；
    提交成功清空上一轮复核字段，等待 reviewer 复核。
    """
    sample = _load_sample(sample_id, db, user, for_update=True)
    _assert_can_edit(sample, user)
    if sample.status not in {"draft", "rejected"}:
        raise HTTPException(status_code=409, detail="该语料已提交或已复核，无需重复提交")
    product = db.get(Product, sample.product_id) if sample.product_id else None
    garment_type = (
        product.garment_type
        if product is not None and getattr(product, "garment_type", None) in ALLOWED_CATEGORIES
        else (sample.category if sample.category in ALLOWED_CATEGORIES else "bra")
    )
    errors = validate_for_submit(
        text=sample.text or "",
        entities=sample.entities or [],
        relations=sample.relations or [],
        negative=sample.negative,
        note=sample.note,
        review_note=sample.review_note,
        garment_type=garment_type,
    )
    if errors:
        raise HTTPException(status_code=422, detail="；".join(errors))
    sample.status = "submitted"
    sample.reviewer_id = None
    sample.review_note = None
    sample.reviewed_at = None
    db.commit()
    db.refresh(sample)
    return _out(sample, db)


@router.post("/kg-text-samples/{sample_id}/review", response_model=KGTextSampleOut)
def review_kg_text_sample(
    sample_id: str,
    payload: KGTextSampleReview,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "reviewer")),
) -> KGTextSampleOut:
    """复核语料：approved→reviewed，rejected→rejected 且 note 必填；禁止自审。"""
    sample = _load_sample(sample_id, db, user, for_update=True)
    if sample.labeler_id == user.id:
        raise HTTPException(status_code=403, detail="不能复核自己标注的语料")
    if sample.status != "submitted":
        raise HTTPException(status_code=409, detail="只有待复核（submitted）的语料可以复核")
    note = (payload.note or "").strip()
    if payload.decision == "rejected" and not note:
        raise HTTPException(status_code=422, detail="驳回必须填写复核意见")
    sample.status = "reviewed" if payload.decision == "approved" else "rejected"
    sample.reviewer_id = user.id
    sample.reviewed_at = datetime.now(UTC)
    sample.review_note = payload.note
    db.commit()
    db.refresh(sample)
    return _out(sample, db)


def _delete_kg_sample_record(
    sample_id: str,
    db: Session,
    user: User,
) -> dict:
    """按单条 DELETE 的权限语义删除一条语料并提交，返回审计信息。

    不存在抛 404，可见性/状态不允许抛 403；调用方（单条或批量）决定如何
    映射错误。只删除 KGTextSample，不级联其他表。
    """
    sample = _load_sample(sample_id, db, user, for_update=True)
    # 单条和批量都调用本函数，权限矩阵只维护这一份：
    # admin 任意；labeler 只能删自己的 draft/rejected；reviewer 已在路由依赖拒绝。
    if user.role != "admin":
        # _load_sample 已保证 labeler 只能看到自己创建的样本；这里再校验一次
        # 归属，避免未来可见性规则放宽后误删他人语料。
        if sample.labeler_id != user.id:
            raise HTTPException(status_code=403, detail="只能删除自己创建的语料")
        if sample.status not in {"draft", "rejected"}:
            raise HTTPException(
                status_code=403,
                detail="只能删除草稿或被驳回的自己的语料",
            )
    audit = {
        "sample_id": sample.id,
        "status": sample.status,
        "source": sample.source,
        "annotation_id": sample.annotation_id,
        "product_id": sample.product_id,
        "labeler_id": sample.labeler_id,
        "deleted_by": user.id,
        "deleted_role": user.role,
    }
    db.delete(sample)
    db.commit()
    # 只有 admin 能删除 reviewed/submitted；已进入复核链路的删除必须可追溯。
    if audit["status"] in {"submitted", "reviewed"}:
        logger.info("kg-text-sample deleted: %s", audit)
    return audit


@router.delete("/kg-text-samples/{sample_id}", status_code=204)
def delete_kg_text_sample(
    sample_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler")),
) -> Response:
    """物理删除一条语料；成功 204，无响应体。

    权限：
    - admin：删除任意语料（含 submitted/reviewed）；删除 reviewed 等已进入
      复核链路的样本时写审计日志（谁、样本、状态、来源、关联标注/商品）。
    - labeler：只能删除自己的 draft/rejected；自己的 submitted/reviewed 返回
      403“只能删除草稿或被驳回的自己的语料”；他人样本不可见/不可删（403）。
    - reviewer：依赖 require_roles 直接 403。
    - 不存在：404。

    只删除 KGTextSample 本身；不触碰 Product、Annotation、商品图片，也不会
    级联删除同一商品的其他语料或教师合成样本。物理删除不可恢复，因此不做
    软删/回收站；审计信息通过服务日志留痕。
    """
    _delete_kg_sample_record(sample_id, db, user)
    return Response(status_code=204)


@router.post("/kg-text-samples/batch-delete", response_model=BatchDeleteOut)
def batch_delete_kg_text_samples(
    payload: BatchDeleteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler")),
) -> BatchDeleteOut:
    """批量删除语料（admin/labeler），逐条复用单条 DELETE 的权限与审计。

    reviewer/user 在依赖层直接 403；labeler 遇到他人样本或自己的
    submitted/reviewed 时把该条放入 `failed` 并保留单条 DELETE 的中文 detail，
    其余可删项继续提交，不会因一条 403 回滚已删除项。
    """
    result = BatchDeleteOut(deleted_ids=[], not_found_ids=[], failed=[])
    for sample_id in payload.ids:
        try:
            _delete_kg_sample_record(sample_id, db, user)
        except HTTPException as exc:
            db.rollback()
            if exc.status_code == 404:
                result.not_found_ids.append(sample_id)
            else:
                result.failed.append(
                    BatchDeleteFailure(id=sample_id, detail=str(exc.detail))
                )
            continue
        except Exception:  # noqa: BLE001 - 单条异常只记该条明细，不影响其余 id
            db.rollback()
            logger.exception("批量删除语料失败: sample_id=%s", sample_id)
            result.failed.append(
                BatchDeleteFailure(id=sample_id, detail="删除失败，请稍后重试")
            )
            continue
        result.deleted_ids.append(sample_id)
    return result
