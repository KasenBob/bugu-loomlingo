from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from PIL import Image
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_optional_user, require_roles
from app.config import get_settings
from app.db import SessionLocal, get_db
from app.eval.service import get_eval_summary
from app.models import Annotation, Generation, Product, ProductImage, User
from app.services.image_edit import ImageEditError, build_prompt, generate_background
from app.schemas import (
    ActiveGenerationUpdate,
    AnnotationOut,
    AnnotationQueueItem,
    AnnotationReview,
    AnnotationSave,
    AnnotationStats,
    AnnotationSubmit,
    AttributeUpdate,
    BackgroundGenerateRequest,
    BatchGenerateRequest,
    BatchGenerationError,
    BatchGenerationOut,
    ComplianceCheck,
    ComplianceCommit,
    ComplianceFixSuggestion,
    ComplianceFixSuggestionRequest,
    ComplianceOut,
    ContentUpdate,
    ExportRequest,
    GenerateRequest,
    GenerationOut,
    ImageOrderUpdate,
    ImageSetRequest,
    ProductCreate,
    ProductImageOut,
    ProductOut,
    ProductWorkflowOut,
    SizeChartUpdate,
    TranslateBatchOut,
    TranslateBatchRequest,
    TranslateOut,
    TranslateRequest,
    UploadOut,
)
from app.services.annotation import (
    ANNOTATION_FIELDS,
    AnnotationPermissionError,
    normalize_labels,
    progress,
    submitted_jsonl,
    upsert_annotation,
    validate_for_submit,
)
from app.services.compliance_llm import (
    RULE_SPECS,
    RULES_VERSION,
    assess_compliance,
    assess_single,
    score_checks,
)
from app.services.content import build_listing
from app.services.detail_page import build_detail_page
from app.services.export import build_export, build_image_set_export
from app.services.image_set import build_image_set
from app.services.llm import CopyGenerationError, suggest_compliance_fix, translate_text
from app.services.long_image import build_ordered_long_image
from app.services.recognition import recognize
from app.services.retrieval import retrieve_for_product, search_knowledge
from app.services.workflow import (
    build_product_workflow,
    generation_ready_error,
    resolve_active_generation,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1")
settings = get_settings()

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000

# Content operations are performed by admins and labelers. Reviewers only
# review annotation submissions; read endpoints stay public for the demo.
CONTENT_WRITE_ROLES = ("admin", "labeler", "user")
require_content_editor = require_roles(*CONTENT_WRITE_ROLES)
require_uploader = require_roles("admin", "labeler", "user")


def _assert_product_access(product: Product | None, user: User | None) -> None:
    """Normal users may only see and touch their own samples."""
    if product is None:
        return
    if user is not None and user.role == "user" and product.owner_id != user.id:
        raise HTTPException(status_code=404, detail="样衣不存在")


def _assert_generation_access(
    generation: Generation | None, user: User | None
) -> None:
    """A normal user may only edit generations of their own samples."""
    if generation is None or user is None or user.role != "user":
        return
    product = generation.product
    if product is None or product.owner_id != user.id:
        raise HTTPException(status_code=404, detail="生成记录不存在")


def _validate_image(content: bytes) -> None:
    """Reject payloads that only pretend to be images (extension is not proof)."""
    try:
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
            image.verify()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="文件内容不是有效图片") from exc
    if width * height > MAX_IMAGE_PIXELS:
        raise HTTPException(status_code=400, detail="图片像素过大，请压缩后再上传")


@router.post("/translate/batch", response_model=TranslateBatchOut)
def translate_batch(payload: TranslateBatchRequest) -> TranslateBatchOut:
    def translate_one(text: str) -> str:
        try:
            return translate_text(text, payload.target_language)[0]
        except CopyGenerationError:
            return ""

    with ThreadPoolExecutor(max_workers=4) as pool:
        translations = list(pool.map(translate_one, payload.texts))
    failed = sum(1 for item in translations if not item)
    return TranslateBatchOut(
        translations=translations,
        target_language=payload.target_language,
        model="batch",
        mock=False,
        failed=failed,
    )


@router.post("/translate", response_model=TranslateOut)
def translate(payload: TranslateRequest) -> TranslateOut:
    try:
        text, model = translate_text(payload.text, payload.target_language)
    except CopyGenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return TranslateOut(
        text=text,
        target_language=payload.target_language,
        model=model,
        mock=model == "local",
    )


@router.post("/uploads", response_model=UploadOut)
async def upload_image(
    file: UploadFile = File(...),
    _user: User = Depends(require_uploader),
) -> UploadOut:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="只支持 JPG / PNG / WebP")

    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="图片不能超过 10MB")
    _validate_image(content)

    filename = f"{uuid4().hex}{suffix}"
    directory = Path(settings.storage_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_bytes(content)
    return UploadOut(url=f"/media/{filename}", filename=filename)


@router.get("/products/{product_id}/images", response_model=list[ProductImageOut])
def list_product_images(
    product_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> list[ProductImage]:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )


@router.post(
    "/products/{product_id}/images", response_model=ProductImageOut, status_code=201
)
async def add_product_image(
    product_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> ProductImage:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="只支持 JPG / PNG / WebP")
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="图片不能超过 10MB")
    _validate_image(content)
    rows = db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    if len(rows) >= 20:
        raise HTTPException(status_code=400, detail="单款套图最多 20 张")
    next_order = max((item.sort_order for item in rows), default=-1) + 1

    directory = Path(settings.storage_dir) / "sets" / product_id
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}{suffix}"
    target = directory / filename
    target.write_bytes(content)
    image = ProductImage(
        id=str(uuid4()),
        product_id=product_id,
        image_url=f"/media/sets/{product_id}/{filename}",
        filename=file.filename or filename,
        kind="upload",
        source="upload",
        sort_order=next_order,
    )
    db.add(image)
    try:
        db.commit()
    except Exception:
        # Keep the database and the filesystem consistent when the insert fails.
        db.rollback()
        target.unlink(missing_ok=True)
        raise
    db.refresh(image)
    return image


@router.post(
    "/products/{product_id}/backgrounds/generate",
    response_model=ProductImageOut,
    status_code=201,
)
def generate_product_background(
    product_id: str,
    payload: BackgroundGenerateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> ProductImage:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    source = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .first()
    )
    if not source:
        raise HTTPException(status_code=400, detail="请先上传样衣图片")
    relative = source.image_url.removeprefix("/media/")
    path = Path(settings.storage_dir) / relative
    if not path.is_file():
        raise HTTPException(status_code=404, detail="样衣图片文件不存在")

    try:
        result = generate_background(
            path.read_bytes(), build_prompt(payload.scene, product, payload.prompt)
        )
    except ImageEditError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    directory = Path(settings.storage_dir) / "backgrounds" / product_id
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.png"
    target = directory / filename
    target.write_bytes(result)
    rows = db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    next_order = max((item.sort_order for item in rows), default=-1) + 1
    image = ProductImage(
        id=str(uuid4()),
        product_id=product_id,
        image_url=f"/media/backgrounds/{product_id}/{filename}",
        filename=f"ai-background-{payload.scene}.png",
        kind="background",
        source="ai",
        sort_order=next_order,
    )
    db.add(image)
    db.commit()
    db.refresh(image)
    return image


@router.delete("/products/{product_id}/images/{image_id}", status_code=204)
def delete_product_image(
    product_id: str,
    image_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Response:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    image = db.get(ProductImage, image_id)
    if not image or image.product_id != product_id:
        raise HTTPException(status_code=404, detail="图片不存在")
    target = Path(settings.storage_dir) / image.image_url.removeprefix("/media/")
    db.delete(image)
    db.commit()
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass
    return Response(status_code=204)


@router.post(
    "/products/{product_id}/image-set/generate", response_model=list[ProductImageOut]
)
def generate_image_set(
    product_id: str,
    payload: ImageSetRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> list[ProductImage]:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    requested = None
    if payload and payload.generation_id:
        requested = db.get(Generation, payload.generation_id)
        if not requested or requested.product_id != product_id:
            raise HTTPException(status_code=404, detail="指定的文案不存在")

    active = resolve_active_generation(db, product)
    if active is None:
        raise HTTPException(status_code=409, detail="请先生成宣传内容")
    if requested is not None and requested.id != active.id:
        raise HTTPException(
            status_code=409,
            detail="只能为当前文案版本生成套图，请先切换版本",
        )
    generation = active
    content = generation.content
    snapshot = Generation(
        id=generation.id,
        product_id=generation.product_id,
        platform=generation.platform,
        language=generation.language,
        variant=generation.variant,
        content=content,
        compliance_score=generation.compliance_score,
        cost_cny=generation.cost_cny,
        latency_ms=generation.latency_ms,
        created_at=generation.created_at,
    )
    if generation.content_confirmed_at is None:
        raise HTTPException(status_code=409, detail="请先确认对外文案")
    if generation.compliance_score is None or generation.compliance_score < 100:
        raise HTTPException(
            status_code=409,
            detail="当前文案未通过合规检查，请先完成第 4 步",
        )

    # Serialize concurrent regenerations of the same product: otherwise two
    # requests can both keep their own generated rows and leave a duplicate set.
    db.execute(select(Product.id).where(Product.id == product_id).with_for_update())
    upload_rows = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id, ProductImage.source == "upload")
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
    uploads = len(upload_rows)
    if uploads + 5 > 20:
        raise HTTPException(
            status_code=400, detail="套图最多 20 张，请先删除一些已上传图片"
        )

    generated_rows = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id, ProductImage.source == "generated")
        .all()
    )

    # Render the new set before touching the old rows/files: a failure while
    # building must not leave the product without its previous image set.
    rendered = list(build_image_set(snapshot, product))

    directory = Path(settings.storage_dir) / "sets" / product_id
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    old_paths = [
        Path(settings.storage_dir) / row.image_url.removeprefix("/media/")
        for row in generated_rows
    ]
    created: list[ProductImage] = []
    try:
        for index, (kind, data) in enumerate(rendered):
            filename = f"generated-{kind}-{uuid4().hex[:8]}.png"
            target = directory / filename
            target.write_bytes(data)
            written.append(target)
            image = ProductImage(
                id=str(uuid4()),
                product_id=product_id,
                image_url=f"/media/sets/{product_id}/{filename}",
                filename=f"{kind}.png",
                kind=kind,
                source="generated",
                sort_order=index,
            )
            db.add(image)
            created.append(image)
        for row in generated_rows:
            db.delete(row)
        for index, image in enumerate(upload_rows):
            image.sort_order = 5 + index
        db.commit()
    except Exception:
        db.rollback()
        for target in written:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    # Old files are removed only after the database swap commits.
    for target in old_paths:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
    for image in created:
        db.refresh(image)
    return created


@router.patch(
    "/products/{product_id}/images/order", response_model=list[ProductImageOut]
)
def reorder_product_images(
    product_id: str,
    payload: ImageOrderUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> list[ProductImage]:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    rows = db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    by_id = {image.id: image for image in rows}
    if len(payload.image_ids) != len(rows) or set(payload.image_ids) != set(by_id):
        raise HTTPException(status_code=400, detail="图片顺序必须包含当前全部套图")
    for index, image_id in enumerate(payload.image_ids):
        by_id[image_id].sort_order = index
    db.commit()
    return sorted(rows, key=lambda image: image.sort_order)


@router.get("/products/{product_id}/long-image.png")
def get_ordered_long_image(product_id: str, db: Session = Depends(get_db)) -> Response:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    images = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
    if not images:
        raise HTTPException(status_code=409, detail="还没有套图，请先生成或上传图片")
    try:
        png = build_ordered_long_image(product, images)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "Content-Disposition": f'inline; filename="long-{product.sku}.png"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/products/{product_id}/images/export")
def export_product_images(product_id: str, db: Session = Depends(get_db)) -> Response:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    generation = resolve_active_generation(db, product)
    if generation is None or generation.content_confirmed_at is None:
        raise HTTPException(status_code=409, detail="请先确认对外文案后再导出")
    images = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
    try:
        detail_png = build_ordered_long_image(product, images)
    except ValueError:
        detail_png = build_detail_page(generation, product) if generation else None
    data, filename = build_image_set_export(product, images, detail_png)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(
    payload: ProductCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    sku = payload.sku or f"PN-{datetime.now():%Y%m%d}-{uuid4().hex[:4].upper()}"
    product = Product(
        id=str(uuid4()),
        sku=sku,
        title=payload.title,
        image_url=payload.image_url,
        attributes={},
        status="draft",
        owner_id=user.id if user.role == "user" else None,
    )
    db.add(product)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="SKU 已存在，请更换后再试") from exc
    db.refresh(product)
    return product


@router.get("/products", response_model=list[ProductOut])
def list_products(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> list[Product]:
    query = db.query(Product)
    if user is not None and user.role == "user":
        query = query.filter(Product.owner_id == user.id)
    return query.order_by(Product.created_at.desc()).limit(50).all()


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> Product:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return product


@router.get("/products/{product_id}/workflow", response_model=ProductWorkflowOut)
def get_product_workflow(
    product_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> ProductWorkflowOut:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return build_product_workflow(db, product)


@router.patch("/products/{product_id}/active-generation", response_model=ProductOut)
def set_active_generation(
    product_id: str,
    payload: ActiveGenerationUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Product:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    if payload.generation_id is None:
        product.active_generation_id = None
    else:
        generation = db.get(Generation, payload.generation_id)
        if not generation or generation.product_id != product_id:
            raise HTTPException(status_code=404, detail="指定的文案不存在")
        product.active_generation_id = generation.id
    db.commit()
    db.refresh(product)
    return product


@router.patch("/products/{product_id}/attributes", response_model=ProductOut)
def update_product_attribute(
    product_id: str,
    payload: AttributeUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    allowed = {field["key"] for field in ANNOTATION_FIELDS}
    if payload.key not in allowed:
        raise HTTPException(status_code=400, detail="不支持的属性字段")
    if payload.value is None and not payload.confirm:
        raise HTTPException(status_code=400, detail="需要提供修改值或确认标记")

    attrs = dict(product.attributes or {})
    items = dict(attrs.get("items") or {})
    if payload.key not in items:
        raise HTTPException(status_code=400, detail="该样衣还没有这个属性")

    item = dict(items[payload.key])
    if payload.value is not None:
        if isinstance(payload.value, list):
            values = [str(part).strip() for part in payload.value if str(part).strip()]
            if not values or len(values) > 12 or any(len(part) > 80 for part in values):
                raise HTTPException(status_code=422, detail="属性值不合法")
            item["value"] = values
        else:
            text = payload.value.strip()
            if not text or len(text) > 200:
                raise HTTPException(status_code=422, detail="属性值不合法")
            item["value"] = text
        item["evidence"] = "人工修改"
    else:
        item["evidence"] = "人工确认"

    item["confidence"] = 1.0
    item["source"] = "human"
    items[payload.key] = item
    attrs["items"] = items
    confidences = [
        float(value.get("confidence", 0))
        for value in items.values()
        if isinstance(value, dict)
    ]
    if confidences:
        attrs["overall_confidence"] = round(sum(confidences) / len(confidences), 4)
    product.attributes = attrs
    if product.status == "confirmed":
        product.status = "recognized"
    db.commit()
    db.refresh(product)
    return product


@router.patch("/products/{product_id}/size-chart", response_model=ProductOut)
def update_size_chart(
    product_id: str,
    payload: SizeChartUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    attrs = dict(product.attributes or {})
    attrs["size_chart"] = [row.model_dump() for row in payload.rows]
    product.attributes = attrs
    db.commit()
    db.refresh(product)
    return product


@router.post("/products/{product_id}/confirm", response_model=ProductOut)
def confirm_product_attributes(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    attrs = product.attributes or {}
    items = attrs.get("items", {}) if isinstance(attrs, dict) else {}
    required = [field["key"] for field in ANNOTATION_FIELDS]
    missing = [key for key in required if key not in items]
    if missing:
        raise HTTPException(
            status_code=409, detail=f"还有 {len(missing)} 个属性缺失，请先重新识别"
        )

    pending = [
        key
        for key in required
        if float((items.get(key) or {}).get("confidence", 0)) < 0.8
    ]
    if pending:
        raise HTTPException(
            status_code=409,
            detail=f"还有 {len(pending)} 个低置信度属性待确认",
        )

    product.status = "confirmed"
    db.commit()
    db.refresh(product)
    return product


@router.delete("/products/{product_id}", status_code=204)
def delete_product(
    product_id: str,
    db: Session = Depends(get_db),
    _user: User = Depends(require_roles("admin")),
) -> Response:
    """Delete a product and everything attached to it (admin only)."""
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    # Lock the product before touching its images so a concurrent image-set
    # regeneration cannot deadlock with the delete (same lock order).
    db.execute(select(Product.id).where(Product.id == product_id).with_for_update())

    image_url = product.image_url
    targets = [
        Path(settings.storage_dir) / image.image_url.removeprefix("/media/")
        for image in db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    ]
    if image_url and image_url.startswith("/media/"):
        targets.append(Path(settings.storage_dir) / Path(image_url).name)

    db.execute(delete(ProductImage).where(ProductImage.product_id == product_id))
    db.execute(delete(Generation).where(Generation.product_id == product_id))
    db.execute(delete(Annotation).where(Annotation.product_id == product_id))
    db.execute(delete(Product).where(Product.id == product_id))
    db.commit()

    # Remove files only after the delete transaction commits.
    for target in targets:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass

    return Response(status_code=204)


@router.post("/products/{product_id}/recognize", response_model=ProductOut)
def recognize_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    product.attributes = recognize(product.image_url)
    product.status = "recognized"
    db.commit()
    db.refresh(product)
    return product


def _create_generation(
    db: Session,
    product: Product,
    platform: str,
    language: str,
    variant: str = "stable",
) -> Generation:
    reason = generation_ready_error(product)
    if reason:
        raise HTTPException(status_code=409, detail=reason)
    attributes = product.attributes or {}
    if not isinstance(attributes, dict) or "items" not in attributes:
        raise HTTPException(status_code=409, detail="请先完成识别，再生成内容")

    sources, rag = retrieve_for_product(product, db=db)
    content = build_listing(
        product,
        platform,
        language,
        variant,
        sources=sources or None,
        rag=rag,
    )
    generation = Generation(
        id=str(uuid4()),
        product_id=product.id,
        platform=platform,
        language=language,
        variant=variant,
        content=content,
        original_content=content,
        compliance_score=content["scores"]["comp"],
        cost_cny=float(content.get("cost_cny") or 0.0),
        latency_ms=int(content.get("latency_ms") or 0),
    )
    db.add(generation)
    db.commit()
    db.refresh(generation)
    return generation


def _create_chinese_original(
    db: Session,
    product: Product,
    platform: str,
    variant: str,
) -> Generation:
    """Refresh the Chinese original without destroying confirmed history.

    Unconfirmed old rows are superseded by the fresh snapshot (there should be
    at most one current row). A confirmed row is an explicit human decision and
    must survive later foreign-language regenerations.
    """
    fresh = _create_generation(db, product, platform, "zh", variant)
    superseded = (
        db.query(Generation)
        .filter(
            Generation.product_id == product.id,
            Generation.platform == platform,
            Generation.language == "zh",
            Generation.variant == variant,
            Generation.id != fresh.id,
            Generation.content_confirmed_at.is_(None),
        )
        .delete(synchronize_session=False)
    )
    if superseded:
        db.commit()
    return fresh


@router.post(
    "/products/{product_id}/generate",
    response_model=GenerationOut,
    status_code=201,
)
def generate_listing(
    product_id: str,
    payload: GenerateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Generation:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    reason = generation_ready_error(product)
    if reason:
        raise HTTPException(status_code=409, detail=reason)
    if payload.language != "zh":
        try:
            _create_chinese_original(db, product, payload.platform, payload.variant)
        except Exception:
            logger.exception("Chinese original generation failed")
    return _create_generation(
        db, product, payload.platform, payload.language, payload.variant
    )


@router.post(
    "/products/{product_id}/generations/batch",
    response_model=BatchGenerationOut,
)
def generate_batch(
    product_id: str,
    payload: BatchGenerateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> BatchGenerationOut:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    reason = generation_ready_error(product)
    if reason:
        raise HTTPException(status_code=409, detail=reason)

    platforms = ("tiktok", "shopee", "lazada")
    combos = [
        (platform, language)
        for platform in platforms
        for language in ("en", "id", "th")
    ]

    # Batch generation is the non-Chinese path, so create the shared Chinese
    # reference once per platform instead of once per foreign language. Doing
    # this before the worker pool also avoids concurrent workers replacing and
    # re-inserting the same zh row.
    ids: list[str] = []
    errors: list[BatchGenerationError] = []
    for platform in platforms:
        try:
            zh = _create_chinese_original(db, product, platform, "stable")
            ids.append(zh.id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Batch Chinese original generation failed")
            db.rollback()
            errors.append(
                BatchGenerationError(
                    platform=platform,
                    language="zh",
                    message=str(exc) or "生成失败",
                )
            )

    def work(platform: str, language: str) -> str:
        worker_db = SessionLocal()
        try:
            worker_product = worker_db.get(Product, product_id)
            if worker_product is None:
                raise RuntimeError("样衣不存在")
            if not payload.force:
                existing = (
                    worker_db.query(Generation)
                    .filter(
                        Generation.product_id == product_id,
                        Generation.platform == platform,
                        Generation.language == language,
                        Generation.variant == "stable",
                    )
                    .order_by(Generation.created_at.desc())
                    .first()
                )
                if existing is not None:
                    return existing.id
            generation = _create_generation(
                worker_db, worker_product, platform, language, "stable"
            )
            return generation.id
        finally:
            worker_db.close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {
            pool.submit(work, platform, language): (platform, language)
            for platform, language in combos
        }
        for future in as_completed(futures):
            platform, language = futures[future]
            try:
                ids.append(future.result())
            except Exception as exc:  # noqa: BLE001
                errors.append(
                    BatchGenerationError(
                        platform=platform,
                        language=language,
                        message=str(exc) or "生成失败",
                    )
                )

    items_by_id = (
        {
            item.id: item
            for item in db.query(Generation).filter(Generation.id.in_(ids)).all()
        }
        if ids
        else {}
    )
    ordered = [
        items_by_id[generation_id]
        for generation_id in ids
        if generation_id in items_by_id
    ]
    return BatchGenerationOut(items=ordered, errors=errors)


@router.get("/products/{product_id}/generations", response_model=list[GenerationOut])
def list_generations(
    product_id: str,
    db: Session = Depends(get_db),
) -> list[Generation]:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return (
        db.query(Generation)
        .filter(Generation.product_id == product_id)
        .order_by(Generation.created_at.desc())
        .limit(20)
        .all()
    )


@router.get("/generations/{generation_id}/detail-page.png")
def get_detail_page(generation_id: str, db: Session = Depends(get_db)) -> Response:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    product = db.get(Product, generation.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    png = build_detail_page(generation, product)
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "Content-Disposition": f'inline; filename="detail-{generation.id[:8]}.png"',
            "Cache-Control": "no-store",
        },
    )


@router.patch("/generations/{generation_id}/content", response_model=GenerationOut)
def update_generation_content(
    generation_id: str,
    payload: ContentUpdate,
    recheck: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Generation:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    if generation.content != payload.content:
        generation.content = payload.content
        generation.content_confirmed_at = None
    if recheck:
        generation.compliance_score = assess_compliance(generation)["score"]
    db.commit()
    db.refresh(generation)
    return generation


@router.post("/generations/{generation_id}/confirm", response_model=GenerationOut)
def confirm_generation_content(
    generation_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Generation:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    product = db.get(Product, generation.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    active = resolve_active_generation(db, product)
    if active is None or active.id != generation.id:
        raise HTTPException(
            status_code=409,
            detail="只能确认当前文案版本，请先切换版本",
        )
    if generation.original_content is None:
        generation.original_content = generation.content
    generation.content_confirmed_at = func.now()
    db.commit()
    db.refresh(generation)
    return generation


@router.post("/generations/{generation_id}/compliance", response_model=ComplianceOut)
def check_generation(
    generation_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> dict:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=409, detail="请先生成文案，再提交合规检查")
    _assert_generation_access(generation, user)

    result = assess_compliance(generation)
    generation.compliance_score = result["score"]
    generation.compliance_checks = result["checks"]
    db.commit()
    db.refresh(generation)
    return result


@router.post("/generations/{generation_id}/compliance/commit", response_model=ComplianceOut)
def commit_generation_compliance(
    generation_id: str,
    payload: ComplianceCommit,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> dict:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=409, detail="请先生成文案，再提交合规检查")
    _assert_generation_access(generation, user)
    if payload.content is not None and payload.content != generation.content:
        generation.content = payload.content
        generation.content_confirmed_at = None
        generation.compliance_score = None
    # The client never supplies the verdict. When a rule_id is present we
    # re-judge only that rule and reuse the last full server verdict for the
    # other rules; otherwise the whole listing is re-checked.
    base = generation.compliance_checks or []
    if payload.rule_id and base:
        updated = assess_single(generation, payload.rule_id)
        merged = [
            updated if item.get("rule_id") == payload.rule_id else item
            for item in base
        ]
        result = score_checks(generation, merged)
    else:
        result = assess_compliance(generation)
    generation.compliance_score = result["score"]
    generation.compliance_checks = result["checks"]
    db.commit()
    db.refresh(generation)
    return result


@router.post("/generations/{generation_id}/compliance/{rule_id}", response_model=ComplianceCheck)
def check_generation_item(
    generation_id: str,
    rule_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> dict:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=409, detail="请先生成文案，再提交合规检查")
    _assert_generation_access(generation, user)
    if rule_id not in {item["rule_id"] for item in RULE_SPECS}:
        raise HTTPException(status_code=404, detail="合规规则不存在")
    return assess_single(generation, rule_id)


@router.post(
    "/generations/{generation_id}/compliance/{rule_id}/suggest",
    response_model=ComplianceFixSuggestion,
)
def suggest_generation_compliance_fix(
    generation_id: str,
    rule_id: str,
    payload: ComplianceFixSuggestionRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> dict:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=409, detail="请先生成文案，再请求修改建议")
    _assert_generation_access(generation, user)
    spec = next((item for item in RULE_SPECS if item["rule_id"] == rule_id), None)
    if spec is None:
        raise HTTPException(status_code=404, detail="合规规则不存在")
    product = db.get(Product, generation.product_id)
    if not product:
        raise HTTPException(status_code=409, detail="样衣不存在")
    suggestion = suggest_compliance_fix(
        product,
        generation,
        rule_id,
        str(spec["category"]),
        payload.message if payload else str(spec["what"]),
        payload.suggestion if payload else "",
    )
    return {"rule_id": rule_id, **suggestion}


@router.post("/generations/{generation_id}/export")
def export_generation(
    generation_id: str,
    payload: ExportRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Response:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    if generation.content_confirmed_at is None:
        raise HTTPException(status_code=409, detail="请先确认对外文案后再导出")
    product = generation.product
    content = payload.content if payload and payload.content else generation.content
    snapshot = Generation(
        id=generation.id,
        product_id=generation.product_id,
        platform=generation.platform,
        language=generation.language,
        variant=generation.variant,
        content=content,
        compliance_score=generation.compliance_score,
        cost_cny=generation.cost_cny,
        latency_ms=generation.latency_ms,
        created_at=generation.created_at,
    )
    set_images = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == generation.product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
    detail_png = None
    if set_images:
        try:
            detail_png = build_ordered_long_image(product, set_images)
        except ValueError:
            detail_png = None
    data, filename = build_export(snapshot, product, set_images, detail_png)
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Files": "listing,size_chart,compliance,attributes,images,manifest",
        },
    )


@router.get("/eval/summary")
def eval_summary() -> dict:
    return get_eval_summary()


@router.get("/knowledge/search")
def knowledge_search(q: str, limit: int = 4, db: Session = Depends(get_db)) -> dict:
    results = search_knowledge(q, limit=limit, db=db)
    return {"query": q, "count": len(results), "results": results}


@router.get("/annotations/fields")
def annotation_fields(_: User = Depends(get_current_user)) -> dict:
    return {"fields": ANNOTATION_FIELDS}


@router.get("/annotations/stats", response_model=AnnotationStats)
def annotation_stats(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnnotationStats:
    total = db.query(Product).count()
    submitted = db.query(Annotation).filter(Annotation.status == "submitted").count()
    reviewed = db.query(Annotation).filter(Annotation.status == "reviewed").count()
    draft = (
        db.query(Annotation).filter(Annotation.status == "draft").count()
        + db.query(Product)
        .outerjoin(Annotation, Annotation.product_id == Product.id)
        .filter(Annotation.id.is_(None))
        .count()
    )
    return AnnotationStats(
        total=total,
        pending=max(0, total - submitted - reviewed),
        draft=draft,
        submitted=submitted,
        reviewed=reviewed,
    )


@router.get("/annotations/queue", response_model=list[AnnotationQueueItem])
def annotation_queue(
    status: str = "all",
    limit: int = 100,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = db.query(Product, Annotation).outerjoin(
        Annotation, Annotation.product_id == Product.id
    )

    if user.role == "labeler":
        # Unannotated tasks plus the labeler's own tasks.
        query = query.filter(
            or_(Annotation.id.is_(None), Annotation.labeler_id == user.id)
        )
    elif user.role == "reviewer":
        # Reviewers work on submitted items; reviewed is history.
        if status in {"pending", "draft", "submitted"}:
            query = query.filter(Annotation.status == "submitted")
        elif status == "reviewed":
            query = query.filter(Annotation.status == "reviewed")
        else:
            query = query.filter(Annotation.status.in_(("submitted", "reviewed")))

    if user.role != "reviewer":
        if status == "pending":
            query = query.filter(
                or_(Annotation.id.is_(None), Annotation.status == "draft")
            )
        elif status in {"draft", "submitted", "reviewed"}:
            query = query.filter(Annotation.status == status)

    rows = (
        query.order_by(Product.created_at.desc()).limit(max(1, min(limit, 200))).all()
    )

    items: list[dict] = []
    for product, annotation in rows:
        items.append(
            {
                "product": ProductOut.model_validate(product),
                "annotation": AnnotationOut.model_validate(annotation)
                if annotation
                else None,
                "progress": progress(annotation.labels) if annotation else 0,
            }
        )
    return items


@router.get("/annotations/export")
def annotation_export(
    _: User = Depends(require_roles("reviewer", "admin")),
    db: Session = Depends(get_db),
) -> Response:
    data = submitted_jsonl(db)
    count = data.count("\n")
    return Response(
        content=data,
        media_type="application/x-ndjson; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="bugu-annotations.jsonl"',
            "X-Annotation-Count": str(count),
        },
    )


@router.get("/annotations/{product_id}")
def get_annotation(
    product_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product_id).one_or_none()
    )

    if annotation is not None:
        if (
            user.role == "labeler"
            and annotation.labeler_id is not None
            and annotation.labeler_id != user.id
        ):
            raise HTTPException(status_code=403, detail="只能查看自己标注的样本")
        if user.role == "reviewer" and annotation.status not in {
            "submitted",
            "reviewed",
        }:
            raise HTTPException(status_code=403, detail="该样本尚未提交复核")

    return {
        "product": ProductOut.model_validate(product),
        "annotation": AnnotationOut.model_validate(annotation) if annotation else None,
        "progress": progress(annotation.labels) if annotation else 0,
    }


@router.put("/annotations/{product_id}", response_model=AnnotationOut)
def save_annotation(
    product_id: str,
    payload: AnnotationSave,
    user: User = Depends(require_roles("labeler", "admin")),
    db: Session = Depends(get_db),
) -> Annotation:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product_id).one_or_none()
    )
    if annotation is not None and annotation.status in {"submitted", "reviewed"}:
        raise HTTPException(status_code=409, detail="已提交或已复核的样本不能直接修改")

    try:
        annotation = upsert_annotation(
            db,
            product,
            user=user,
            labels=payload.labels,
            notes=payload.notes,
        )
    except AnnotationPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if annotation.status == "rejected":
        annotation.status = "draft"
        annotation.reviewer = None
        annotation.reviewer_id = None
        annotation.review_note = None
        annotation.reviewed_at = None
        db.commit()
        db.refresh(annotation)
    return annotation


@router.post("/annotations/{product_id}/submit", response_model=AnnotationOut)
def submit_annotation(
    product_id: str,
    payload: AnnotationSubmit,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Annotation:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product_id).one_or_none()
    )
    if annotation is not None:
        if (
            annotation.labeler_id is not None
            and annotation.labeler_id != user.id
            and user.role != "admin"
        ):
            raise HTTPException(status_code=403, detail="只能提交自己标注的样本")
        if annotation.status in {"submitted", "reviewed"}:
            raise HTTPException(status_code=409, detail="该样本已提交，无需重复提交")
        if payload.labels:
            annotation.labels = normalize_labels(payload.labels)
        if payload.notes is not None:
            annotation.notes = payload.notes
        if annotation.labeler_id is None:
            # Legacy row created before auth: claim it on submit.
            annotation.labeler_id = user.id
            annotation.labeler = user.display_name
    else:
        # Build the row in this transaction; do not commit before validation.
        annotation = Annotation(
            id=str(uuid4()),
            product_id=product.id,
            labels=normalize_labels(payload.labels),
            notes=payload.notes,
            labeler=user.display_name,
            labeler_id=user.id,
        )
        db.add(annotation)

    missing = validate_for_submit(annotation.labels)
    if missing:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=f"还有 {len(missing)} 项未标注：{'、'.join(missing)}",
        )

    annotation.labels = normalize_labels(annotation.labels)
    annotation.status = "submitted"
    annotation.reviewer = None
    annotation.reviewer_id = None
    annotation.review_note = None
    annotation.reviewed_at = None
    product.status = "annotated"
    db.commit()
    db.refresh(annotation)
    return annotation


@router.post("/annotations/{product_id}/review", response_model=AnnotationOut)
def review_annotation(
    product_id: str,
    payload: AnnotationReview,
    user: User = Depends(require_roles("reviewer", "admin")),
    db: Session = Depends(get_db),
) -> Annotation:
    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product_id).one_or_none()
    )
    if not annotation:
        raise HTTPException(status_code=404, detail="标注记录不存在")
    if annotation.status != "submitted":
        raise HTTPException(status_code=409, detail="只有已提交的标注可以复核")
    if annotation.labeler_id == user.id:
        raise HTTPException(status_code=403, detail="不能复核自己标注的样本")
    if payload.decision == "rejected" and not (payload.note or "").strip():
        raise HTTPException(status_code=422, detail="驳回必须填写原因")

    annotation.reviewer = user.display_name
    annotation.reviewer_id = user.id
    annotation.review_note = payload.note
    annotation.reviewed_at = datetime.now(UTC)
    annotation.status = payload.decision
    db.commit()
    db.refresh(annotation)
    return annotation
