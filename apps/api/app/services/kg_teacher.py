"""教师语料生成：reviewed 标注 → 三种风格的教师文案 + 确定性实体/关系。

【职责】
1. 把 reviewed Annotation 的字段值整理成事实清单，要求教师模型逐字覆盖；
2. 实体/关系不交给模型自由发挥：按随 app 分发的 ontology（经 kg_text 读取）
   training_only 的固定映射，
   用字符串查找计算 offset，保证“文本 ↔ 实体 ↔ 关系”一一可训练；
3. 校验失败重试，重试仍失败则该风格不写库；全部失败由路由返回 502。

【为什么事实和标注分离】
教师模型只写自然语言；如果让它同时输出 offset，模型很难保证精确，容易产生
看起来合理但不可训练的标注。确定性映射 + 校验让错误在入库前暴露。
"""
from __future__ import annotations

import re
from typing import Any

from app.services import llm
from app.services.annotation import fields_for, normalize_labels
from app.services.kg_text import validate_for_submit

STYLES = ("listing_short", "detail_long", "buyer_colloquial")

# 8 属性 → (ontology entity_type, relation_type)。category 是 Product 本体，
# 其余值通过固定关系连到 Product；与 ontology training_only 端点一致。
ATTRIBUTE_MAP: dict[str, tuple[str, str | None]] = {
    "category": ("Product", None),
    "cup": ("Cup", "HAS_CUP"),
    # 肩带/花边是结构类型，不是卖点/面料成分；必须使用训练层专有实体，
    # 否则“固定肩带”会被标成 Feature，“光面”会被标成 Fabric。
    "strap": ("Strap", "HAS_STRAP"),
    "lace": ("Trim", "HAS_TRIM"),
    "fabric": ("Fabric", "HAS_FABRIC"),
    "craft": ("Craft", "HAS_CRAFT"),
    "style": ("Scenario", "SUITABLE_FOR"),
    "selling_points": ("Feature", "HAS_FEATURE"),
    "waist_type": ("Fit", "HAS_FIT"),
    "fit": ("Fit", "HAS_FIT"),
    "gusset": ("Gusset", "HAS_GUSSET"),
}


class TeacherInputError(ValueError):
    """标注事实不足，无法生成（路由转 422，不调用 LLM）。"""


class TeacherCorpusError(RuntimeError):
    """教师文案缺少事实、offset 不一致或 ontology 校验不通过。"""


def _split_values(value: str) -> list[str]:
    """卖点可能写成“透气、舒适”；多值必须分别成实体，不能拼成一个短语。"""
    return [part.strip() for part in re.split(r"[、,，;；/]+", value) if part.strip()]


def build_facts(labels: dict[str, Any], garment_type: str) -> list[dict[str, str]]:
    """从标注 labels 抽取出必须写入正文的事实清单（顺序固定）。

    参数:
        labels: Annotation.labels；
        garment_type: bra / women_panty / men_panty。
    返回:
        [{"key", "label", "value", "entity_type", "relation"}, ...]。
    异常:
        TeacherInputError：缺少任一品类必需属性，或属性值不在键映射中。
    """
    normalized = normalize_labels(labels, garment_type)
    missing = [
        field["label"]
        for field in fields_for(garment_type)
        if not normalized.get(field["key"])
    ]
    if missing:
        raise TeacherInputError(f"标注缺少必需属性：{'、'.join(missing)}")
    facts: list[dict[str, str]] = []
    for field in fields_for(garment_type):
        key = field["key"]
        raw = normalized[key]
        values = _split_values(raw) if key == "selling_points" else [raw]
        for value in values:
            if key not in ATTRIBUTE_MAP:
                raise TeacherInputError(f"暂不支持生成该属性的事实映射：{field['label']}")
            entity_type, relation = ATTRIBUTE_MAP[key]
            facts.append(
                {
                    "key": key,
                    "label": field["label"],
                    "value": value,
                    "entity_type": entity_type,
                    "relation": relation or "",
                }
            )
    return facts


def _fact_pattern(value: str) -> re.Pattern[str]:
    """事实值的宽松匹配：允许模型按中文习惯省略/调整空格与斜杠写法。

    标注选项里常见 ``3/4 杯``、``锦纶/氨纶``；教师模型实际输出常写成
    ``3/4杯``、``锦纶 / 氨纶``。实体 offset 必须仍然指向原文，所以这里
    不直接改写正文，而是构造允许字符间出现空白、兼容全/半角斜杠的正则，
    再用命中的原始片段作为实体 text。
    """
    chars: list[str] = []
    for char in value.strip():
        if char.isspace():
            continue
        if char in "/／":
            chars.append("[/／]")
        else:
            chars.append(re.escape(char))
    if not chars:
        return re.compile(r"(?!)")
    return re.compile(r"\s*".join(chars), re.IGNORECASE)


def map_entities(
    text: str, facts: list[dict[str, str]]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """按字符串查找把事实映射为实体和关系；不依赖模型输出 offset。

    参数:
        text: 教师生成正文；
        facts: build_facts 的结果。
    返回:
        (entities, relations)，可直接写入 KGTextSample。
    异常:
        TeacherCorpusError：正文缺少任一必需事实值。
    """
    positions: list[tuple[int, int] | None] = [None] * len(facts)
    occupied: list[tuple[int, int]] = []
    # 长值优先：避免“U凸”先占了长值的一部分导致后面找不到完整短语。
    for index in sorted(range(len(facts)), key=lambda i: (-len(facts[i]["value"]), i)):
        value = facts[index]["value"]
        pattern = _fact_pattern(value)
        match = next(
            (
                candidate
                for candidate in pattern.finditer(text)
                if all(
                    candidate.end() <= left or candidate.start() >= right
                    for left, right in occupied
                )
            ),
            None,
        )
        if match is None:
            raise TeacherCorpusError(
                f"生成文本缺少必需事实：{facts[index]['label']}={value}"
            )
        positions[index] = (match.start(), match.end())
        occupied.append((match.start(), match.end()))

    entities: list[dict[str, Any]] = []
    for index, fact in enumerate(facts):
        start, end = positions[index]  # type: ignore[misc]
        entities.append(
            {
                "id": f"e{index + 1}",
                "type": fact["entity_type"],
                # 使用原文切片而不是事实清单里的原值：模型可能输出
                # “3/4杯”而标注是“3/4 杯”，实体必须与 offset 完全一致。
                "text": text[start:end],
                "start": start,
                "end": end,
            }
        )
    product_id = next(
        (entity["id"] for entity in entities if entity["type"] == "Product"), None
    )
    if product_id is None:
        raise TeacherCorpusError("标注缺少 Product（品类）实体，无法建立关系")
    relations: list[dict[str, str]] = []
    for index, fact in enumerate(facts):
        if not fact["relation"]:
            continue
        relations.append(
            {
                "head": product_id,
                "relation": fact["relation"],
                "tail": f"e{index + 1}",
            }
        )
    return entities, relations


def generate_teacher_text(
    style: str,
    facts: list[dict[str, str]],
    feedback: str | None = None,
) -> tuple[str, str]:
    """薄包装：固定走 llm.generate_teacher_text，方便测试替换。"""
    return llm.generate_teacher_text(style, facts, feedback=feedback)


def generate_for_style(
    style: str,
    facts: list[dict[str, str]],
    attempts: int = 2,
    garment_type: str = "bra",
) -> tuple[str, list[dict[str, Any]], list[dict[str, str]], str]:
    """生成一个风格的教师样本；缺事实/offset 错误自动重试，最终失败抛错。

    返回:
        (text, entities, relations, model_name)。
    异常:
        TeacherCorpusError：重试 attempts 次后仍无法得到可训练结果。
    """
    last_error = ""
    for _ in range(max(1, attempts)):
        try:
            text, model = generate_teacher_text(
                style, facts, feedback=last_error or None
            )
            entities, relations = map_entities(text, facts)
            errors = validate_for_submit(
                text=text,
                entities=entities,
                relations=relations,
                negative=False,
                note=None,
                review_note=None,
                garment_type=garment_type,
            )
            if errors:
                raise TeacherCorpusError("；".join(errors))
            return text, entities, relations, model
        except Exception as exc:  # noqa: BLE001 - 单个风格失败由调用方降级
            last_error = str(exc)
    raise TeacherCorpusError(last_error or "教师模型生成失败")
