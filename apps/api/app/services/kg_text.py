"""知识图谱抽取语料的校验与 split 规则（t128）。

【职责】
1. 从随 app 分发的 app/data/kg/ontology.json 的 extraction_training 层读取实体/关系标签；
2. 提交时校验文案长度、实体 offset、实体不重叠、关系引用和端点类型；
3. 按 product_id 稳定计算 train/dev/test，保证同一商品不跨 split，
   test 一旦分出就永远不回流。

【为什么单独放 service】路由只负责权限与持久化，校验规则要能被脚本和测试复用；
  ontology 缺失时使用内置快照兜底，规则数据随 app 分发，不依赖仓库 docs 目录。
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

# 与 t97 ontology 的 extraction_training 层保持一致；文件缺失时回退到这里。
_FALLBACK_ENTITY_TYPES = (
    "Product",
    "Craft",
    "Cup",
    "Strap",
    "Fabric",
    "Trim",
    "Feature",
    "Scenario",
    "Fit",
    "Gusset",
)
_FALLBACK_RELATION_TYPES = (
    "HAS_CRAFT",
    "HAS_CUP",
    "HAS_STRAP",
    "HAS_FABRIC",
    "HAS_TRIM",
    "HAS_FEATURE",
    "HAS_FIT",
    "HAS_GUSSET",
    "SUITABLE_FOR",
)
_FALLBACK_ENDPOINTS = {
    "HAS_CRAFT": ("Product", "Craft"),
    "HAS_CUP": ("Product", "Cup"),
    "HAS_STRAP": ("Product", "Strap"),
    "HAS_FABRIC": ("Product", "Fabric"),
    "HAS_TRIM": ("Product", "Trim"),
    "HAS_FEATURE": (("Product", "Craft"), "Feature"),
    "HAS_FIT": ("Product", "Fit"),
    "HAS_GUSSET": ("Product", "Gusset"),
    "SUITABLE_FOR": ("Product", "Scenario"),
}
ALLOWED_CATEGORIES = ("bra", "women_panty", "men_panty")
SPLITS = ("train", "dev", "test")

# 品类投影：语料标注只能出现该品类真实存在的实体/关系。
# 与前端 KG_ENTITY_TYPES_BY_GARMENT 保持一致；未知品类时仍用完整 ontology。
_GARMENT_ENTITY_TYPES = {
    "bra": frozenset({"Product", "Craft", "Cup", "Strap", "Fabric", "Trim", "Feature", "Scenario"}),
    "women_panty": frozenset({"Product", "Craft", "Fit", "Fabric", "Feature", "Scenario", "Gusset"}),
    "men_panty": frozenset({"Product", "Craft", "Fit", "Fabric", "Feature", "Scenario", "Gusset"}),
}
_GARMENT_RELATION_TYPES = {
    "bra": frozenset({"HAS_CRAFT", "HAS_CUP", "HAS_STRAP", "HAS_FABRIC", "HAS_TRIM", "HAS_FEATURE", "SUITABLE_FOR"}),
    "women_panty": frozenset({"HAS_CRAFT", "HAS_FABRIC", "HAS_FEATURE", "HAS_FIT", "HAS_GUSSET", "SUITABLE_FOR"}),
    "men_panty": frozenset({"HAS_CRAFT", "HAS_FABRIC", "HAS_FEATURE", "HAS_FIT", "HAS_GUSSET", "SUITABLE_FOR"}),
}


def allowed_entity_types_for_garment(garment_type: str) -> frozenset[str]:
    """返回某品类允许的语料实体类型；未知品类退回完整 ontology。"""
    entity_types, _, _ = training_contract()
    return _GARMENT_ENTITY_TYPES.get(garment_type, entity_types)


def allowed_relation_types_for_garment(garment_type: str) -> frozenset[str]:
    """返回某品类允许的语料关系类型；未知品类退回完整 ontology。"""
    _, relation_types, _ = training_contract()
    return _GARMENT_RELATION_TYPES.get(garment_type, relation_types)


def _ontology_path() -> Path:
    """返回随 app 分发的 ontology.json；文件缺失时由 training_contract() 回退内置快照。"""
    return Path(__file__).resolve().parents[1] / "data" / "kg" / "ontology.json"


@lru_cache(maxsize=1)
def training_contract() -> tuple[frozenset[str], frozenset[str], dict[str, tuple[tuple[str, ...], str]]]:
    """读取 training_only 标签和关系端点。

    返回:
        (entity_types, relation_types, endpoints)
        endpoints[relation] = (允许的 head 类型元组, 允许的 tail 类型)

    为什么读 ontology 而不是硬编码：t97 契约是唯一事实源；测试/脚本都以
    ontology 为准。解析失败时回退内置快照，不影响已部署服务。
    """
    path = _ontology_path()
    entity_types: tuple[str, ...] = _FALLBACK_ENTITY_TYPES
    relation_types: tuple[str, ...] = _FALLBACK_RELATION_TYPES
    endpoints = dict(_FALLBACK_ENDPOINTS)
    if path is not None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            training = raw.get("extraction_training") or {}
            entities = training.get("entity_types")
            relations = training.get("relation_types")
            if isinstance(entities, list) and entities:
                entity_types = tuple(str(item) for item in entities)
            if isinstance(relations, list) and relations:
                relation_types = tuple(str(item) for item in relations)
            parsed: dict[str, tuple[tuple[str, ...], str]] = {}
            for name, edge in (raw.get("edge_types") or {}).items():
                if not isinstance(edge, dict) or not edge.get("training_only"):
                    continue
                source = edge.get("from")
                target = edge.get("to")
                if isinstance(source, str):
                    sources = (source,)
                elif isinstance(source, list):
                    sources = tuple(str(item) for item in source)
                else:
                    continue
                if isinstance(target, str):
                    parsed[str(name)] = (sources, target)
            if parsed:
                endpoints = parsed
        except Exception:  # noqa: BLE001 - 文件损坏时回退内置快照，提交仍做基本校验
            pass
    return frozenset(entity_types), frozenset(relation_types), endpoints


def split_for_product(product_id: str) -> str:
    """按 product_id 稳定分配 split：70% train / 20% dev / 10% test。

    用 SHA-256 前 4 字节取模，跨进程/跨导出稳定；同一商品所有文本同 split，
    因此 test 商品不会因多次导出回流到 train/dev。
    """
    digest = hashlib.sha256(product_id.encode("utf-8")).digest()
    bucket = int.from_bytes(digest[:4], "big") % 10
    if bucket <= 6:
        return "train"
    if bucket <= 8:
        return "dev"
    return "test"


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def validate_for_submit(
    *,
    text: str,
    entities: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    negative: bool,
    note: str | None,
    review_note: str | None = None,
    garment_type: str = "bra",
) -> list[str]:
    """校验提交的语料，返回中文错误列表；空列表表示通过。

    参数:
        text: 文案原文；长度按 Python 字符计（中文/emoji 都算 1）。
        entities/relations: JSONB 里的原始结构，可能来自草稿，需逐项防御。
        negative: 是否为无关系负例。
        note/review_note: 备注；负例至少有一个非空（兼容复核备注）。

    返回:
        list[str]：可展示给标注员的中文错误；路由用 “；” 拼接成 422。

    为什么提交才校验 offset：草稿允许边写边存半成品，提交才要求可训练。
    """
    errors: list[str] = []
    entity_types, relation_types, endpoints = training_contract()
    allowed_entity_types = allowed_entity_types_for_garment(garment_type)
    allowed_relation_types = allowed_relation_types_for_garment(garment_type)

    length = len(text)
    if length < 20 or length > 300:
        errors.append("文案长度需为 20–300 个字符")
    if not entities:
        errors.append("至少需要 1 个实体")

    ids: dict[str, str] = {}
    spans: list[tuple[int, int, str]] = []
    for index, entity in enumerate(entities, start=1):
        if not isinstance(entity, dict):
            errors.append(f"第 {index} 个实体格式不正确")
            continue
        entity_id = entity.get("id")
        entity_type = entity.get("type")
        entity_text = entity.get("text")
        start = entity.get("start")
        end = entity.get("end")
        if not isinstance(entity_id, str) or not entity_id.strip():
            errors.append(f"第 {index} 个实体缺少 id")
            continue
        if entity_id in ids:
            errors.append(f"实体 id 重复：{entity_id}")
            continue
        ids[entity_id] = str(entity_type)
        if entity_type not in entity_types:
            errors.append(f"实体类型不在 ontology training_only 中：{entity_type}")
        elif entity_type not in allowed_entity_types:
            errors.append(f"实体类型「{entity_type}」不适用于当前品类 {garment_type}")
        if not isinstance(entity_text, str) or entity_text == "":
            errors.append(f"实体 {entity_id} 的 text 不能为空")
            continue
        if not isinstance(start, int) or not isinstance(end, int) or isinstance(start, bool) or isinstance(end, bool):
            errors.append(f"实体 {entity_id} 的 start/end 必须是整数")
            continue
        if start < 0 or end <= start or end > length:
            errors.append(f"实体 {entity_id} 的 offset 越界或顺序错误")
            continue
        if text[start:end] != entity_text:
            errors.append(
                f"实体 {entity_id} 的 offset 与 text 不一致："
                f"text[{start}:{end}]={text[start:end]!r}，实体值为 {entity_text!r}"
            )
            continue
        spans.append((start, end, entity_id))

    spans.sort()
    for previous, current in zip(spans, spans[1:]):
        if current[0] < previous[1]:
            errors.append(f"实体 {previous[2]} 与 {current[2]} 的区间重叠")

    seen_relations: set[tuple[str, str, str]] = set()
    for index, relation in enumerate(relations, start=1):
        if not isinstance(relation, dict):
            errors.append(f"第 {index} 条关系格式不正确")
            continue
        head = relation.get("head")
        tail = relation.get("tail")
        relation_type = relation.get("relation")
        if relation_type not in relation_types:
            errors.append(f"关系类型不在 ontology training_only 中：{relation_type}")
            continue
        if relation_type not in allowed_relation_types:
            errors.append(f"关系类型「{relation_type}」不适用于当前品类 {garment_type}")
            continue
        if not isinstance(head, str) or head not in ids:
            errors.append(f"关系 {relation_type} 的 head 不存在：{head}")
            continue
        if not isinstance(tail, str) or tail not in ids:
            errors.append(f"关系 {relation_type} 的 tail 不存在：{tail}")
            continue
        key = (head, str(relation_type), tail)
        if key in seen_relations:
            errors.append(f"重复关系：{head} {relation_type} {tail}")
            continue
        seen_relations.add(key)
        if relation_type in endpoints:
            allowed_sources, target = endpoints[relation_type]
            if ids.get(head) not in allowed_sources or ids.get(tail) != target:
                errors.append(
                    f"关系 {relation_type} 端点类型不匹配："
                    f"{ids.get(head)} → {ids.get(tail)}，允许 "
                    f"{'/'.join(allowed_sources)} → {target}"
                )

    if negative:
        if relations:
            errors.append("negative=true 时 relations 必须为空")
        if not (_text(note).strip() or _text(review_note).strip()):
            errors.append("negative=true 时必须在 note 写明负例原因")
    return errors
