"""Derived five-step workflow state for a product.

No new table is introduced: every field is derived from ``products``,
``generations`` and ``product_images`` so existing rows remain readable.
"""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Generation, Product, ProductImage
from app.schemas import ProductWorkflowOut, WorkflowStepOut

STEP_TITLES = {
    1: "上传并识别",
    2: "确认属性",
    3: "生成内容",
    4: "合规检查",
    5: "文案确认",
    6: "套图与导出",
}

STEP_KEYS = {
    1: "recognize",
    2: "confirm_attributes",
    3: "generate_content",
    4: "compliance",
    5: "copy_confirm",
    6: "assets",
}

STEP_BLOCKING_REASONS = {
    1: "请先上传样衣并完成识别",
    2: "请先确认全部属性",
    3: "请先生成内容",
    4: "请先完成合规检查并确保通过",
    5: "请先确认对外文案",
    6: "请先生成套图或上传图片",
}

CONFIRMED_STATUSES = frozenset({"confirmed", "annotated"})


def has_recognized_attributes(product: Product) -> bool:
    """Whether recognition produced the eight attribute items."""
    attributes = product.attributes or {}
    return isinstance(attributes, dict) and bool(attributes.get("items"))


def generation_ready_error(product: Product) -> str | None:
    """A readable 409 reason when content generation would skip a step."""
    if not has_recognized_attributes(product):
        return "请先完成识别，确认全部属性后再生成内容"
    if product.status not in CONFIRMED_STATUSES:
        return "请先确认全部属性，再生成内容"
    return None


def _latest_generation(db: Session, product_id: str) -> Generation | None:
    return (
        db.query(Generation)
        .filter(Generation.product_id == product_id)
        .order_by(Generation.created_at.desc(), Generation.id.desc())
        .first()
    )


def resolve_active_generation(db: Session, product: Product) -> Generation | None:
    """Return the explicit current copy, falling back to the latest when unset.

    A dangling or cross-product ``active_generation_id`` is treated as invalid
    instead of silently selecting another version. The FK uses
    ``ON DELETE SET NULL``, so a deleted active row normally becomes ``None``
    and falls back to the latest generation.
    """
    if product.active_generation_id is None:
        return _latest_generation(db, product.id)
    generation = db.get(Generation, product.active_generation_id)
    if generation is None or generation.product_id != product.id:
        return None
    return generation


def _generation_count(db: Session, product_id: str) -> int:
    return int(
        db.query(func.count(Generation.id))
        .filter(Generation.product_id == product_id)
        .scalar()
        or 0
    )


def _images_count(db: Session, product_id: str) -> int:
    return int(
        db.query(func.count(ProductImage.id))
        .filter(ProductImage.product_id == product_id)
        .scalar()
        or 0
    )


def _compliance_passed(latest: Generation | None) -> bool:
    """A stored score of 100 means no warn/high checks; lower scores keep step 4 open."""
    return bool(
        latest is not None
        and latest.compliance_score is not None
        and latest.compliance_score >= 100
    )


def build_product_workflow(db: Session, product: Product) -> ProductWorkflowOut:
    latest = _latest_generation(db, product.id)
    active = resolve_active_generation(db, product)
    generation_count = _generation_count(db, product.id)
    images_count = _images_count(db, product.id)

    step1 = (
        product.status == "recognized"
        or product.status in CONFIRMED_STATUSES
        or has_recognized_attributes(product)
    )
    step2 = (
        step1
        and product.status in CONFIRMED_STATUSES
        and has_recognized_attributes(product)
    )
    step3 = step2 and active is not None
    step4 = step3 and _compliance_passed(active)
    step5 = step4 and active is not None and active.content_confirmed_at is not None
    step6 = step5 and images_count > 0
    completed = [step1, step2, step3, step4, step5, step6]

    current_step = next(
        (number for number, done in enumerate(completed, start=1) if not done),
        6,
    )
    fully_completed = all(completed)
    blocking_reason = None if fully_completed else STEP_BLOCKING_REASONS[current_step]

    steps = [
        WorkflowStepOut(
            step=number,
            key=STEP_KEYS[number],
            title=STEP_TITLES[number],
            status=(
                "completed"
                if done
                else ("current" if number == current_step else "locked")
            ),
            locked=not done and number != current_step,
            completed=done,
            blocking_reason=None if done else blocking_reason,
        )
        for number, done in enumerate(completed, start=1)
    ]

    return ProductWorkflowOut(
        product_id=product.id,
        product_status=product.status,
        current_step=current_step,
        steps=steps,
        latest_generation_id=latest.id if latest else None,
        active_generation_id=active.id if active else None,
        generation_count=generation_count,
        compliance_score=active.compliance_score if active else None,
        images_count=images_count,
        blocking_reason=blocking_reason,
    )
