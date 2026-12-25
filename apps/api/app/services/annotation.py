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

import hashlib
import json
import re
from datetime import UTC
from typing import Any

from sqlalchemy.orm import Session

from app.models import Annotation, Product, User
from app.services.media import resolve_media_path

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

# 女裤字段：8 项结构与文胸对齐（都是 1 个品类 + 7 个事实/卖点），
# 但部位/工艺含义完全不同。单独一份定义，避免把 cup/strap/lace
# 这类文胸字段带进女裤的识别、确认、标注和文案。
WOMEN_PANTY_FIELDS: list[dict[str, Any]] = [
    {"key": "category", "label": "品类", "options": ["女裤", "其他"]},
    {"key": "waist_type", "label": "腰型", "options": ["高腰", "中腰", "低腰", "其他"]},
    {"key": "fit", "label": "版型", "options": ["三角裤", "平角裤", "丁字裤", "修身", "直筒", "阔腿", "锥形", "其他"]},
    {"key": "fabric", "label": "面料", "options": ["棉/氨纶", "锦纶/氨纶", "莫代尔", "蕾丝/网纱", "西装面料", "牛仔", "其他"]},
    {"key": "craft", "label": "工艺", "options": ["无痕裁剪", "包边", "压线", "蕾丝拼接", "口袋", "其他"]},
    {"key": "style", "label": "风格", "options": ["通勤", "休闲", "运动", "度假", "其他"]},
    {"key": "gusset", "label": "内裆", "options": ["纯棉裆", "棉裆", "网眼裆", "无痕裆", "其他"]},
    {"key": "selling_points", "label": "卖点", "options": ["不勒", "透气", "无痕", "垂感", "舒适", "百搭"]},
]

# 男裤字段：与女裤共用 size/waist/hip 尺码，但部位换成腰型/版型/囊袋。
# 平角/三角/运动/宽松是首版支持的四个版型；不引入 cup/strap/lace。
MEN_PANTY_FIELDS: list[dict[str, Any]] = [
    {"key": "category", "label": "品类", "options": ["男裤", "其他"]},
    {"key": "waist_type", "label": "腰型", "options": ["中腰", "低腰", "高腰", "其他"]},
    {"key": "fit", "label": "版型", "options": ["平角裤", "三角裤", "运动", "宽松", "其他"]},
    {"key": "fabric", "label": "面料", "options": ["棉/氨纶", "锦纶/氨纶", "莫代尔", "冰丝", "其他"]},
    {"key": "craft", "label": "工艺", "options": ["无痕裁剪", "包边", "压线", "U凸立体", "其他"]},
    {"key": "style", "label": "风格", "options": ["通勤", "休闲", "运动", "居家", "其他"]},
    {"key": "gusset", "label": "囊袋/内裆", "options": ["囊袋", "U凸", "纯棉裆", "其他"]},
    {"key": "selling_points", "label": "卖点", "options": ["透气", "不勒", "无痕", "支撑", "舒适", "百搭"]},
]

# 品类 → 字段集。未知/空值一律按文胸处理，兼容未迁移的老数据。
FIELDS_BY_GARMENT: dict[str, list[dict[str, Any]]] = {
    "bra": ANNOTATION_FIELDS,
    "women_panty": WOMEN_PANTY_FIELDS,
    "men_panty": MEN_PANTY_FIELDS,
}

# 三个跨品类结构化字段：不属于 8 个识别属性，不出现在识别/确认/文案链路，
# 但标注员需要能单独填写，并随 reviewed 数据集一起导出。
# required=False 表示可以不填；一旦传了 key，就必须通过长度/格式校验。
OPTIONAL_ANNOTATION_FIELDS: list[dict[str, Any]] = [
    {
        "key": "material_composition",
        "label": "材质成分",
        "options": [],
        "optional": True,
        "max_length": 200,
        "placeholder": "如：锦纶82%/氨纶18%",
        "pattern": r"\d+\s*%",
    },
    {
        "key": "care_instructions",
        "label": "洗护说明",
        "options": [],
        "optional": True,
        "max_length": 500,
        "placeholder": "如：手洗、不可漂白、阴凉处晾干",
    },
    {
        "key": "size_range",
        "label": "尺码范围",
        "options": [],
        "optional": True,
        "max_length": 64,
        "placeholder": "如：S-XL",
    },
]
OPTIONAL_FIELD_KEYS = [field["key"] for field in OPTIONAL_ANNOTATION_FIELDS]


def fields_for(garment_type: str | None) -> list[dict[str, Any]]:
    """按品类返回字段定义；未知品类回退文胸。

    参数:
        garment_type: ``products.garment_type``，可为 None（老数据）。
    返回:
        list[dict]：含 key/label/options 的字段定义。
    """
    return FIELDS_BY_GARMENT.get(garment_type or "bra", ANNOTATION_FIELDS)


def annotation_fields_for(garment_type: str | None) -> list[dict[str, Any]]:
    """标注页字段 = 该品类 8 个识别属性 + 3 个跨品类结构化字段。

    识别/确认继续用 fields_for（严格的 8 项），只有标注页/标注导出
    需要额外的材质、洗护、尺码范围。
    """
    return fields_for(garment_type) + OPTIONAL_ANNOTATION_FIELDS


# 女裤文案禁用词：识别/人工误填的文胸词一旦进入 title/bullets 就会
# 让平台判错类目，所以内容服务在模型返回后用它做最后一道拦截。
BRA_TERMS = (
    "文胸", "内衣", "杯型", "罩杯", "肩带", "聚拢", "无钢圈", "钢圈",
    "下胸围", "上胸围", "bra", "cup", "underwire", "push-up", "strap", "bust",
)


def contains_bra_terms(text: str) -> bool:
    """判断文本是否含文胸专属词（大小写不敏感）。

    参数:
        text: 待检查文案。
    返回:
        bool：命中任一 ``BRA_TERMS`` 即 True。
    """
    lowered = text.lower()
    return any(term.lower() in lowered for term in BRA_TERMS)


# 只保留 8 个已知属性 + 3 个选填结构化字段、去掉首尾空白、丢弃空值：
# 存库前先干净，进度计算和"是否可提交"才可信。
def normalize_labels(
    labels: dict[str, str] | None, garment_type: str = "bra"
) -> dict[str, str]:
    """
    把用户提交的标注清洗成对应品类的 8 个属性 + 3 个选填结构化字段。

    参数：labels —— {key: value} 原始输入，可为 None；
          garment_type —— bra/women_panty，决定保留哪些 key。
    返回：dict，仅保留该品类字段；值去首尾空白，空值丢弃。
    回退：不抛异常，未知键直接忽略（防止旧前端多传字段）。
    流程：第2步 属性确认（存库前统一清洗）。
    """
    source = labels or {}
    result: dict[str, str] = {}
    keys = [field["key"] for field in annotation_fields_for(garment_type)]
    for key in keys:
        value = source.get(key)
        if isinstance(value, str):
            value = value.strip()
        if value:
            result[key] = value
    return result


def validate_structured_fields(labels: dict[str, str] | None) -> list[str]:
    """校验三个选填结构化字段；返回中文错误列表，[] 表示通过。

    规则：key 可以不出现；出现时必须是字符串、去空白后非空、长度不超限；
    material_composition 还必须含 ``\\d+\\s*%``（如“锦纶82%”）。
    路由层在保存/提交写库前调用，失败转 422，避免无效值落库。
    """
    source = labels or {}
    errors: list[str] = []
    for field in OPTIONAL_ANNOTATION_FIELDS:
        key = field["key"]
        if key not in source:
            continue
        value = source.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{field['label']}不能为空")
            continue
        text = value.strip()
        if len(text) > field["max_length"]:
            errors.append(f"{field['label']}不能超过 {field['max_length']} 字")
            continue
        pattern = field.get("pattern")
        if pattern and not re.search(pattern, text):
            errors.append(f"{field['label']}需包含数字和百分比（如 锦纶82%）")
        if key == "material_composition":
            # 成分是事实数据：允许四舍五入误差，但不能出现 82%+82% 或 95%+95% 这种合计明显不等于 100% 的值。
            nums = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*%", text)]
            if nums:
                total = sum(nums)
                if not (98 <= total <= 102):
                    errors.append(
                        f"材质成分百分比合计需为 100%（允许 98%–102%），当前为 {total:g}%"
                    )
    return errors


# 8 个识别属性的值必须落在当前品类的允许词条里。前端下拉框虽然限制了
# 选项，但接口也会被脚本、旧客户端或手工请求调用；不在后端兜底的话，
# 错字或跨品类词条（如男裤填“3/4 杯”）会直接进入 reviewed 训练导出。
_OPTION_SEPARATOR = re.compile(r"[/／、,，;；]+")
_MULTI_VALUE_KEYS = frozenset({"selling_points"})


def validate_option_values(
    labels: dict[str, str] | None, garment_type: str = "bra"
) -> list[str]:
    """校验已填写的 8 个属性值是否都属于该品类允许词条。

    参数:
        labels: 原始标注映射，允许包含空值、未知键和未填字段。
        garment_type: bra / women_panty / men_panty，决定字段集和词条。
    返回:
        list[str]：中文错误列表；[] 表示通过。
    规则:
        - 只校验已填的非空值；缺失项交给 validate_for_submit 报错；
        - 非 selling_points 字段必须与 options 中某项完全相等；
        - selling_points 是多选，按 ``/``、``／``、``、``、逗号、分号拆开后逐项校验。
    """
    source = labels or {}
    errors: list[str] = []
    for field in fields_for(garment_type):
        key = field["key"]
        value = source.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        text = value.strip()
        options = field["options"]
        if key in _MULTI_VALUE_KEYS:
            parts = [
                part.strip()
                for part in _OPTION_SEPARATOR.split(text)
                if part.strip()
            ]
            if not parts:
                errors.append(f"{field['label']}不能为空")
                continue
            invalid = [part for part in parts if part not in options]
            if invalid:
                errors.append(
                    f"{field['label']}包含不在允许词条中的值：{'、'.join(invalid)}"
                )
        elif text not in options:
            errors.append(f"{field['label']}不在允许词条中：{text}")
    return errors


# 已填字段数（0~8），前端进度条直接用；
# 基于归一化结果计算，所以"填了空格"不算完成。
def progress(labels: dict[str, str] | None, garment_type: str = "bra") -> int:
    """
    已填字段数，前端进度条直接用。

    参数：labels —— 标注输入；garment_type —— 决定字段集。
    返回：int，0~8。
    回退：基于 normalize_labels 计算，填了空格不算完成。
    流程：第2步 属性确认。
    """
    normalized = normalize_labels(labels, garment_type)
    return sum(1 for field in fields_for(garment_type) if normalized.get(field["key"]))


# 返回缺失字段的中文标签（如 ["杯型", "面料"]）而不是 key，
# 路由层可以直接拼成用户能读的报错，不用再查一次映射。
def validate_for_submit(
    labels: dict[str, str] | None, garment_type: str = "bra"
) -> list[str]:
    """
    检查是否 8 个字段都填了，返回缺失项的中文标签。

    参数：labels —— 标注输入；garment_type —— 决定字段集。
    返回：list[str]，如 ["杯型", "面料"]；全部填齐返回 []。
    回退：不抛异常，路由层直接把标签拼进 422 提示。
    流程：第2步 属性确认（提交前校验）。
    """
    normalized = normalize_labels(labels, garment_type)
    return [
        field["label"]
        for field in fields_for(garment_type)
        if not normalized.get(field["key"])
    ]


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
    annotation.labels = normalize_labels(labels, product.garment_type)
    annotation.notes = notes
    db.commit()
    db.refresh(annotation)
    return annotation


def _image_sha256(image_url: str | None) -> str | None:
    """计算商品主图的真实内容 SHA-256；远程图/文件缺失返回 None。

    不能对 image_url 字符串做 hash 冒充图片 hash，否则测试集按 SHA 排除会失效。
    """
    path = resolve_media_path(image_url)
    if path is None:
        return None
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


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
            "annotation_id": annotation.id,
            "sku": product.sku,
            "title": product.title,
            "image_url": product.image_url,
            "garment_type": product.garment_type,
            "dataset_type": product.dataset_type,
            "labels": annotation.labels,
            "labeler": annotation.labeler,
            "reviewer": annotation.reviewer,
            "status": annotation.status,
            "notes": annotation.notes,
            "reviewed_at": annotation.reviewed_at.astimezone(UTC).isoformat()
            if annotation.reviewed_at
            else None,
            "updated_at": annotation.updated_at.astimezone(UTC).isoformat()
            if annotation.updated_at
            else None,
            "image_sha256": _image_sha256(product.image_url),
            "split": "train",
        }
        lines.append(json.dumps(record, ensure_ascii=False))
    return "\n".join(lines) + ("\n" if lines else "")
