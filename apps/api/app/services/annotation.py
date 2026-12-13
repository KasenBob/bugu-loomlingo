"""人工标注服务：8 字段标注、进度/校验、以及 reviewed 数据的 JSONL 导出。

【输入】product、当前 user、labels（8 个字段的中文值）、notes。
【输出】Annotation 行（labeler/labeler_id/labels/notes/status），
        以及 submitted_jsonl() 生成的 JSONL 文本（每行一个已审样本）。
【外部 API】无。
【失败回退】非本人且非 admin 修改他人标注 → AnnotationPermissionError（403）；
        提交前用 validate_for_submit 返回缺失字段的中文名，由路由层转 422。
【六步位置】与第 2 步「确认属性」共用同一套字段定义（ANNOTATION_FIELDS），
        标注结果同时是识别模型的回归/评测集来源（见 eval/）。
"""

from __future__ import annotations

import json
from datetime import UTC
from typing import Any

from sqlalchemy.orm import Session

from app.models import Annotation, Product, User

# 唯一字段定义源：识别提示词的选项、确认页下拉框、标注页、导出 JSONL
# 都从这里派生。新增一个属性只需要改这一处，避免四处枚举不同步。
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


# 只保留 8 个已知字段、去掉首尾空白、丢弃空值：
# 存库前先干净，进度计算和"是否可提交"才可信。
def normalize_labels(labels: dict[str, str] | None) -> dict[str, str]:
    """
    把用户提交的标注清洗成 8 个已知字段。

    参数：labels —— {key: value} 原始输入，可为 None。
    返回：dict，仅保留 FIELD_KEYS 中的键，值去首尾空白，空值丢弃。
    回退：不抛异常，未知键直接忽略（防止旧前端多传字段）。
    流程：第2步 属性确认（存库前统一清洗）。
    """
    source = labels or {}
    result: dict[str, str] = {}
    for key in FIELD_KEYS:
        value = source.get(key)
        if isinstance(value, str):
            value = value.strip()
        if value:
            result[key] = value
    return result


# 已填字段数（0~8），前端进度条直接用；
# 基于归一化结果计算，所以"填了空格"不算完成。
def progress(labels: dict[str, str] | None) -> int:
    """
    已填字段数，前端进度条直接用。

    参数：labels —— 标注输入。
    返回：int，0~8。
    回退：基于 normalize_labels 计算，填了空格不算完成。
    流程：第2步 属性确认。
    """
    normalized = normalize_labels(labels)
    return sum(1 for key in FIELD_KEYS if normalized.get(key))


# 返回缺失字段的中文标签（如 ["杯型", "面料"]）而不是 key，
# 路由层可以直接拼成用户能读的报错，不用再查一次映射。
def validate_for_submit(labels: dict[str, str] | None) -> list[str]:
    """
    检查是否 8 个字段都填了，返回缺失项的中文标签。

    参数：labels —— 标注输入。
    返回：list[str]，如 ["杯型", "面料"]；全部填齐返回 []。
    回退：不抛异常，路由层直接把标签拼进 422 提示。
    流程：第2步 属性确认（提交前校验）。
    """
    normalized = normalize_labels(labels)
    return [field["label"] for field in ANNOTATION_FIELDS if not normalized.get(field["key"])]


# 语义化权限异常：路由层捕获后返回 403 中文提示，
# 而不是笼统的 500。
class AnnotationPermissionError(PermissionError):
    """标注员越权访问/修改他人标注时抛出；路由层转为 403，避免被笼统的 500 吞掉。"""


# 一个商品只保留一行标注（one_or_none）：
# - 首次标注：创建行并记录 labeler / labeler_id；
# - 历史行（认证上线前创建，labeler_id 为空）：第一个登录的标注员认领；
# - 已属于他人且当前用户不是 admin：拒绝，防止互相覆盖训练数据。
def upsert_annotation(
    db: Session,
    product: Product,
    *,
    user: User,
    labels: dict[str, str] | None,
    notes: str | None,
) -> Annotation:
    """
    写入或更新某商品的标注行（一个商品只保留一行）。

    参数：db —— 会话；product —— 商品；user —— 当前登录用户（权限判断）；
          labels —— 8 字段；notes —— 备注。
    返回：Annotation，已 commit/refresh。
    回退：历史行（labeler_id 为空）由第一个登录的标注员认领；已属于他人且当前用户
          不是 admin 时抛 AnnotationPermissionError（路由层转 403 中文提示）。
    流程：第2步 属性确认。
    """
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


# 只导出 status=reviewed 的样本，按 updated_at 升序：
# 顺序稳定，方便下游训练脚本复现同一份数据；
# 末尾补换行，符合 JSONL 以行分隔的约定，管道工具不会吞最后一行。
def submitted_jsonl(db: Session) -> str:
    """
    导出已复核样本为 JSONL（一行一条，供训练脚本直接读）。

    参数：db —— 会话。
    返回：str，status=reviewed 的行按 updated_at 升序，末尾带换行。
    回退：无数据返回空串；不抛异常。
    流程：第2步 属性确认（标注数据的下游出口）。
    """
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
