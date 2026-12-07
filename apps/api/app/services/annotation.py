from __future__ import annotations

import json
from datetime import UTC
from typing import Any

from sqlalchemy.orm import Session

from app.models import Annotation, Product, User

ANNOTATION_FIELDS: list[dict[str, Any]] = [
    {"key": "category", "label": "品类", "options": ["文胸", "内裤", "套装", "背心", "其他"]},
    {"key": "cup", "label": "杯型", "options": ["1/2 杯", "3/4 杯", "全罩杯", "无钢圈", "其他"]},
    {"key": "strap", "label": "肩带", "options": ["固定", "可拆卸", "交叉", "无肩带", "其他"]},
    {"key": "lace", "label": "花边", "options": ["无痕冰丝", "蕾丝", "网纱", "光面", "其他"]},
    {"key": "fabric", "label": "面料", "options": ["锦纶/氨纶", "棉/氨纶", "莫代尔", "蕾丝/网纱", "其他"]},
    {"key": "craft", "label": "工艺", "options": ["果冻条", "无钢圈", "无感标签", "果冻条+无钢圈", "其他"]},
    {"key": "style", "label": "风格", "options": ["通勤", "少女", "运动", "性感", "无痕", "其他"]},
    {
        "key": "selling_points",
        "label": "卖点",
        "options": ["聚拢", "不勒", "透气", "无痕", "防滑", "舒适"],
    },
]
FIELD_KEYS = [field["key"] for field in ANNOTATION_FIELDS]


def normalize_labels(labels: dict[str, str] | None) -> dict[str, str]:
    source = labels or {}
    result: dict[str, str] = {}
    for key in FIELD_KEYS:
        value = source.get(key)
        if isinstance(value, str):
            value = value.strip()
        if value:
            result[key] = value
    return result


def progress(labels: dict[str, str] | None) -> int:
    normalized = normalize_labels(labels)
    return sum(1 for key in FIELD_KEYS if normalized.get(key))


def validate_for_submit(labels: dict[str, str] | None) -> list[str]:
    normalized = normalize_labels(labels)
    return [field["label"] for field in ANNOTATION_FIELDS if not normalized.get(field["key"])]


class AnnotationPermissionError(PermissionError):
    """Raised when a labeler touches someone else's annotation."""


def upsert_annotation(
    db: Session,
    product: Product,
    *,
    user: User,
    labels: dict[str, str] | None,
    notes: str | None,
) -> Annotation:
    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product.id).one_or_none()
    )
    if annotation is None:
        from uuid import uuid4

        annotation = Annotation(
            id=str(uuid4()),
            product_id=product.id,
            labeler=user.display_name,
            labeler_id=user.id,
        )
        db.add(annotation)
    elif annotation.labeler_id is None:
        # Legacy row from before auth: first authenticated labeler claims it.
        annotation.labeler_id = user.id
        annotation.labeler = user.display_name
    elif annotation.labeler_id != user.id and user.role != "admin":
        raise AnnotationPermissionError("只能修改自己标注的样本")

    annotation.labeler = annotation.labeler or user.display_name
    annotation.labels = normalize_labels(labels)
    annotation.notes = notes
    db.commit()
    db.refresh(annotation)
    return annotation


def submitted_jsonl(db: Session) -> str:
    rows = (
        db.query(Product, Annotation)
        .join(Annotation, Annotation.product_id == Product.id)
        .filter(Annotation.status == "reviewed")
        .order_by(Annotation.updated_at.asc())
        .all()
    )
    lines: list[str] = []
    for product, annotation in rows:
        record = {
            "product_id": product.id,
            "sku": product.sku,
            "title": product.title,
            "image_url": product.image_url,
            "labels": annotation.labels,
            "labeler": annotation.labeler,
            "reviewer": annotation.reviewer,
            "status": annotation.status,
            "notes": annotation.notes,
            "updated_at": annotation.updated_at.astimezone(UTC).isoformat()
            if annotation.updated_at
            else None,
        }
        lines.append(json.dumps(record, ensure_ascii=False))
    return "\n".join(lines) + ("\n" if lines else "")
