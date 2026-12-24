#!/usr/bin/env python3
"""把人工复核后的标注 JSONL 构建成知识图谱三元组（节点 / 边 / 覆盖率统计）。

职责
----
读取标注系统的 reviewed JSONL，按随 app 分发的 app/data/kg/ontology.json 的节点/边契约生成
nodes.jsonl、edges.jsonl、stats.json。只做离线构建，不写数据库、不改 API。

数据流
------
JSONL 行
  -> 过滤（reviewed / 冻结测试集排除 / split 仅 train|val / 证据链检查）
  -> 受控词表与别名归一化（av:<attribute_key>:<slug>）
  -> 节点：Category / Attribute / AttributeValue / Material / Craft / Style /
           SellingPoint / Product / Image / Annotation / Origin / Market / Rule
  -> 边：IMAGE_SHOWS_ATTRIBUTE_VALUE、ATTRIBUTE_VALUE_BELONGS_TO_ATTRIBUTE、
         CATEGORY_HAS_ATTRIBUTE、ATTRIBUTE_VALUE_IMPLIES_SELLING_POINT、
         CRAFT_USES_MATERIAL、PRODUCT_HAS_ORIGIN、PRODUCT_TARGETS_MARKET、
         MARKET_HAS_RULE、ANNOTATION_REFERENCES_IMAGE、PRODUCT_HAS_IMAGE、
         PRODUCT_HAS_CATEGORY、ANNOTATION_ABOUT_PRODUCT
  -> 稳定排序 / 去重 后写 JSONL 与统计

关键约束
--------
* 等价的一条记录只接受 status=reviewed；draft/submitted/rejected 拒绝。
* 按 t97 契约，冻结核查清单（--exclude-manifest 或显式 --exclude-image-ids）
  是必填的前置输入：没有排除来源必须 fail-closed，不生成任何节点/边。
  显式传入空字符串 --exclude-image-ids "" 表示“明确无排除项”，用于本地空跑。
* 默认按 t97 证据链契约 fail-closed：缺 annotation_id / reviewed_at /
  image_sha256 / split / labeler / reviewer 的 reviewed 行直接拒绝，不用
  product_id、updated_at、URL hash 或 train 伪造，也不写入任何节点/边。
* 测试集排除按真实 image_sha256 / annotation_id / image_id 等匹配；缺真实
  image_sha256 且 manifest 含 SHA 时以 IMAGE_HASH_UNAVAILABLE 拒绝。
* 输入必须标记 dataset_type=annotation；workflow 样张不得进入图谱。
* 同一产品/图片重复出现但归一化标签不一致时拒绝，避免静默覆盖。
* 别名只在 (garment_type, attribute_key) 上下文内匹配，不跨属性合并。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_ONTOLOGY = REPO_ROOT / "apps" / "api" / "app" / "data" / "kg" / "ontology.json"
DEFAULT_RULES = (
    REPO_ROOT / "apps" / "api" / "app" / "data" / "platform_rules" / "tiktok.rules.json"
)
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "output"
DEFAULT_EXTRACTOR_VERSION = "kg-triples-1.0"

SUPPORTED_GARMENTS = ("bra", "women_panty", "men_panty")
GARMENT_CATEGORY_NAMES = {"bra": "文胸", "women_panty": "女裤", "men_panty": "男裤"}
GARMENT_ALIASES = {"bra": ["内衣", "bra"], "women_panty": ["女裤", "women's panty"],
                   "men_panty": ["男裤", "men's panty"]}
CATEGORY_SLUGS = {
    "文胸": "bra",
    "女裤": "women_panty",
    "男裤": "men_panty",
    "内裤": "panty",
    "套装": "set",
    "背心": "vest",
    "其他": "other",
}
MARKET_ENGLISH = {
    "ID": "Indonesia",
    "TH": "Thailand",
    "MY": "Malaysia",
    "VN": "Vietnam",
    "PH": "Philippines",
    "US": "United States (reference)",
}
ORIGIN_NAMES = {"CN": "中国", "CN-GD-PN": "普宁（广东，中国）"}

SOURCE_ANNOTATION = "annotation_jsonl"
SOURCE_MANUAL = "manual_curation"
SOURCE_KNOWLEDGE = "knowledge_base"
SOURCE_RULE = "platform_rule"
SOURCE_PRODUCT = "product_profile"

# 标注页新增的三个选填结构化字段，不属于 ontology 的 8 个识别属性；
# 它们保留在导出 JSONL 的 labels 里，但不应计入 unknown_fields 或生成节点。
OPTIONAL_ANNOTATION_KEYS = {
    "material_composition",
    "care_instructions",
    "size_range",
}

ALLOWED_SPLITS = {"train", "val"}
DISALLOWED_STATUSES = {"draft", "submitted", "rejected"}

# 规范值 -> 稳定 ASCII slug。没有列在这里的值会先尝试别名表的 canonical_id，
# 再按 hash 回退（未知自由文本），保证同一输入重复运行 ID 稳定。
CANONICAL_SLUGS: dict[tuple[str, str], str] = {
    ("cup", "1/2 杯"): "half_cup",
    ("cup", "3/4 杯"): "three_quarter_cup",
    ("cup", "全罩杯"): "full_cup",
    ("cup", "无钢圈"): "no_underwire",
    ("strap", "固定"): "fixed",
    ("strap", "可拆卸"): "detachable",
    ("strap", "交叉"): "cross",
    ("strap", "无肩带"): "strapless",
    ("lace", "无痕冰丝"): "seamless_ice_silk",
    ("lace", "蕾丝"): "lace",
    ("lace", "网纱"): "mesh",
    ("lace", "光面"): "smooth",
    ("fabric", "锦纶/氨纶"): "nylon_spandex",
    ("fabric", "棉/氨纶"): "cotton_spandex",
    ("fabric", "莫代尔"): "modal",
    ("fabric", "蕾丝/网纱"): "lace_mesh",
    ("fabric", "西装面料"): "suit_fabric",
    ("fabric", "牛仔"): "denim",
    ("fabric", "冰丝"): "ice_silk",
    ("craft", "果冻条"): "jelly_strip",
    ("craft", "无钢圈"): "no_underwire",
    ("craft", "无感标签"): "tagless",
    ("craft", "果冻条+无钢圈"): "jelly_strip_no_underwire",
    ("craft", "无痕裁剪"): "seamless_cut",
    ("craft", "包边"): "binding",
    ("craft", "压线"): "stitching",
    ("craft", "蕾丝拼接"): "lace_splicing",
    ("craft", "口袋"): "pocket",
    ("craft", "U凸立体"): "u_convex_3d",
    ("style", "通勤"): "commute",
    ("style", "少女"): "girly",
    ("style", "运动"): "sport",
    ("style", "性感"): "sexy",
    ("style", "无痕"): "seamless",
    ("style", "休闲"): "casual",
    ("style", "度假"): "vacation",
    ("style", "居家"): "home",
    ("selling_points", "聚拢"): "push_up",
    ("selling_points", "不勒"): "no_dig",
    ("selling_points", "透气"): "breathable",
    ("selling_points", "无痕"): "seamless",
    ("selling_points", "防滑"): "anti_slip",
    ("selling_points", "舒适"): "comfortable",
    ("selling_points", "垂感"): "drape",
    ("selling_points", "百搭"): "versatile",
    ("waist_type", "高腰"): "high_waist",
    ("waist_type", "中腰"): "mid_waist",
    ("waist_type", "低腰"): "low_waist",
    ("fit", "三角裤"): "brief",
    ("fit", "平角裤"): "boxer_brief",
    ("fit", "丁字裤"): "thong",
    ("fit", "修身"): "slim",
    ("fit", "直筒"): "straight",
    ("fit", "阔腿"): "wide_leg",
    ("fit", "锥形"): "tapered",
    ("fit", "运动"): "sport",
    ("fit", "宽松"): "loose",
    ("gusset", "纯棉裆"): "pure_cotton_gusset",
    ("gusset", "棉裆"): "cotton_gusset",
    ("gusset", "网眼裆"): "mesh_gusset",
    ("gusset", "无痕裆"): "seamless_gusset",
    ("gusset", "囊袋"): "pouch",
    ("gusset", "U凸"): "u_convex",
}
for _attr in ("cup", "strap", "lace", "fabric", "craft", "style", "selling_points",
              "waist_type", "fit", "gusset"):
    CANONICAL_SLUGS.setdefault((_attr, "其他"), "other")

# 知识库中有明确依据的工艺-材质关系；不凭共现猜关系。
CRAFT_MATERIAL_LINKS = {
    ("lace_splicing", "lace_mesh"): (
        "KN-FAB-018",
        "知识库 KN-FAB-018：蕾丝拼接使用蕾丝/网纱材质；仅作检索线索，非官方结论。",
    ),
}


class BuildError(Exception):
    """不可恢复的构建错误（文件缺失、清单缺失、输出不可写等）。"""


def _norm_surface(value: Any) -> str:
    """统一全半角、大小写、空白与斜杠，但不改写业务语义。"""
    text = unicodedata.normalize("NFKC", str(value)).strip().lower()
    text = text.replace("／", "/")
    text = re.sub(r"\s*/\s*", "/", text)
    return re.sub(r"\s+", " ", text)


def _short_hash(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:8]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now_iso_from_mtime(path: Path) -> str:
    stamp = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).replace(microsecond=0)
    return stamp.isoformat()


def _safe_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


@dataclass
class Ontology:
    """ontology.json 中被构建器消费的索引。"""

    raw: dict[str, Any]
    schema_version: str
    fields_by_garment: dict[str, list[dict[str, Any]]]
    alias_index: dict[tuple[str, str, str], list[dict[str, Any]]]
    market_names: dict[str, str]
    aliases: list[dict[str, Any]]

    @classmethod
    def load(cls, path: Path) -> "Ontology":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise BuildError(f"ontology 不存在：{path}") from exc
        except json.JSONDecodeError as exc:
            raise BuildError(f"ontology JSON 无法解析：{path}: {exc}") from exc
        alias_index: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        vocab = raw["controlled_vocab"]
        for entry in vocab.get("aliases", []):
            surfaces = [entry["canonical"], *entry.get("aliases", [])]
            for garment in entry.get("garment_types", []):
                for surface in surfaces:
                    key = (garment, entry["attribute_key"], _norm_surface(surface))
                    alias_index.setdefault(key, []).append(entry)
        return cls(
            raw=raw,
            schema_version=str(raw.get("schema_version", "")),
            fields_by_garment=vocab["annotation_fields_by_garment"],
            alias_index=alias_index,
            market_names=dict(vocab.get("markets", {}).get("market_names", {})),
            aliases=list(vocab.get("aliases", [])),
        )

    def fields(self, garment_type: str) -> list[dict[str, Any]]:
        return self.fields_by_garment.get(garment_type, [])

    def resolve(self, garment_type: str, attribute_key: str, raw_value: Any) -> "Resolution":
        surface = str(raw_value).strip()
        norm = _norm_surface(surface)
        entries = self.alias_index.get((garment_type, attribute_key, norm), [])
        unique: dict[str, dict[str, Any]] = {}
        for entry in entries:
            unique.setdefault(entry["canonical_id"], entry)
        if len(unique) > 1:
            return Resolution(
                attribute_key=attribute_key,
                raw=surface,
                canonical=surface,
                slug=f"ambiguous_{_short_hash(norm)}",
                node_id=f"av:{attribute_key}:ambiguous:{_short_hash(norm)}",
                aliases=[],
                node_alias_status="ambiguous",
                edge_status="ambiguous",
                normalized=False,
                garment_types=[garment_type],
                ambiguous=True,
            )
        if len(unique) == 1:
            entry = next(iter(unique.values()))
            canonical = entry["canonical"]
            node_id = entry["canonical_id"]
            slug = node_id.rsplit(":", 1)[-1]
            edge_status = "alias" if norm != _norm_surface(canonical) else "canonical"
            return Resolution(
                attribute_key=attribute_key,
                raw=surface,
                canonical=canonical,
                slug=slug,
                node_id=node_id,
                aliases=list(entry.get("aliases", [])),
                node_alias_status="canonical",
                edge_status=edge_status,
                normalized=True,
                garment_types=list(entry.get("garment_types", [garment_type])),
            )
        # “其他”是受控占位值：即使某个字段（如 selling_points）的选项表没有列出，
        # 也要保留节点、不参与卖点/工艺等语义推导。
        if norm == _norm_surface("其他"):
            return Resolution(
                attribute_key=attribute_key,
                raw=surface,
                canonical="其他",
                slug="other",
                node_id=f"av:{attribute_key}:other",
                aliases=[],
                node_alias_status="other_placeholder",
                edge_status="other_placeholder",
                normalized=True,
                garment_types=[garment_type],
                is_placeholder=True,
            )
        field_def = next(
            (item for item in self.fields(garment_type) if item["key"] == attribute_key),
            None,
        )
        options = field_def.get("options", []) if field_def else []
        option_lookup = {_norm_surface(option): option for option in options}
        canonical = option_lookup.get(norm)
        if canonical is not None:
            slug = CANONICAL_SLUGS.get((attribute_key, canonical))
            if not slug:
                slug = f"value_{_short_hash(canonical)}"
            is_placeholder = canonical == "其他"
            return Resolution(
                attribute_key=attribute_key,
                raw=surface,
                canonical=canonical,
                slug=slug,
                node_id=f"av:{attribute_key}:{slug}",
                aliases=[],
                node_alias_status="other_placeholder" if is_placeholder else "canonical",
                edge_status="other_placeholder" if is_placeholder else "canonical",
                normalized=True,
                garment_types=[garment_type],
                is_placeholder=is_placeholder,
            )
        return Resolution(
            attribute_key=attribute_key,
            raw=surface,
            canonical=surface,
            slug=f"unmapped_{_short_hash(norm)}",
            node_id=f"av:{attribute_key}:unmapped:{_short_hash(norm)}",
            aliases=[],
            node_alias_status="unmapped",
            edge_status="unmapped",
            normalized=False,
            garment_types=[garment_type],
        )


@dataclass
class Resolution:
    attribute_key: str
    raw: str
    canonical: str
    slug: str
    node_id: str
    aliases: list[str]
    node_alias_status: str
    edge_status: str
    normalized: bool
    garment_types: list[str]
    is_placeholder: bool = False
    ambiguous: bool = False


@dataclass
class ExclusionIndex:
    """冻结测试集 / 显式排除列表的匹配索引与清单摘要。"""

    manifest_sha256: str
    source_description: str
    keys: dict[str, set[str]] = field(
        default_factory=lambda: {
            "image_sha256": set(),
            "annotation_id": set(),
            "image_id": set(),
            "product_id": set(),
            "sku": set(),
            "image_url": set(),
        }
    )
    tokens: set[str] = field(default_factory=set)
    record_ids: dict[tuple[str, str], str] = field(default_factory=dict)
    matched_count: int = 0

    def add_value(self, key: str, value: Any, record_id: str | None = None) -> None:
        text = str(value).strip() if value is not None else ""
        if not text:
            return
        if key in self.keys:
            self.keys[key].add(text)
        self.tokens.add(text)
        if record_id:
            self.record_ids[(key, text)] = record_id

    def add_record(self, record: dict[str, Any]) -> None:
        record_id = str(
            record.get("record_id")
            or record.get("annotation_id")
            or record.get("image_id")
            or record.get("product_id")
            or record.get("sku")
            or ""
        )
        for key in self.keys:
            if key in record:
                values = record[key]
                for value in _safe_list(values):
                    self.add_value(key, value, record_id or None)

    def add_token(self, token: str) -> None:
        for key in self.keys:
            self.add_value(key, token)

    def match(self, candidates: dict[str, str]) -> tuple[str, str, str | None] | None:
        for key in ("image_sha256", "annotation_id", "image_id", "product_id", "sku"):
            value = candidates.get(key, "")
            if value and value in self.keys.get(key, set()):
                return key, value, self.record_ids.get((key, value))
        for key, value in candidates.items():
            if value and value in self.tokens:
                return key, value, self.record_ids.get((key, value))
        return None


def _load_exclusion_index(
    manifest_paths: Iterable[Path], id_groups: Iterable[list[str]]
) -> ExclusionIndex:
    manifest_paths = list(manifest_paths)
    id_groups = [group for group in id_groups]
    if not manifest_paths and not id_groups:
        raise BuildError(
            "MANIFEST_MISSING_OR_FROZEN：必须提供 --exclude-manifest 或 "
            "--exclude-image-ids（显式空集合用 --exclude-image-ids \"\"）"
        )
    index = ExclusionIndex(manifest_sha256="", source_description="")
    components: list[dict[str, Any]] = []
    file_hashes: list[str] = []
    for path in manifest_paths:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise BuildError(f"测试集清单不可读取：{path}: {exc}") from exc
        digest = _sha256_bytes(raw)
        file_hashes.append(digest)
        components.append({"kind": "manifest_file", "name": path.name, "sha256": digest})
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise BuildError(f"测试集清单不是 UTF-8：{path}") from exc
        try:
            data = json.loads(text)
            objects = data if isinstance(data, list) else [data]
        except json.JSONDecodeError:
            objects = []
            for line_no, line in enumerate(text.splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    objects.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise BuildError(
                        f"测试集清单第 {line_no} 行无法解析：{path}: {exc}"
                    ) from exc

        def consume(obj: Any) -> None:
            if isinstance(obj, list):
                for item in obj:
                    consume(item)
                return
            if not isinstance(obj, dict):
                if isinstance(obj, str):
                    index.add_token(obj)
                return
            if any(key in obj for key in index.keys):
                index.add_record(obj)
            for nested_key in (
                "records",
                "test_records",
                "items",
                "test_set",
                "tests",
                "manifest",
            ):
                nested = obj.get(nested_key)
                if isinstance(nested, (list, dict)):
                    consume(nested)
            for list_key in (
                "image_ids",
                "product_ids",
                "annotation_ids",
                "skus",
                "image_urls",
                "image_sha256s",
            ):
                values = obj.get(list_key)
                if isinstance(values, list):
                    for value in values:
                        if isinstance(value, dict):
                            consume(value)
                        elif isinstance(value, str):
                            index.add_token(value)

        for obj in objects:
            consume(obj)
    id_tokens: list[str] = []
    for group in id_groups:
        for token in group:
            for piece in str(token).split(","):
                cleaned = piece.strip()
                if cleaned:
                    id_tokens.append(cleaned)
    for token in sorted(set(id_tokens)):
        index.add_token(token)
        components.append({"kind": "explicit_image_id", "value": token})
    if file_hashes and len(components) == len(file_hashes) and len(manifest_paths) == 1:
        index.manifest_sha256 = file_hashes[0]
    else:
        canonical = json.dumps(components, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        index.manifest_sha256 = _sha256_bytes(canonical.encode("utf-8"))
    if manifest_paths and id_tokens:
        index.source_description = "manifest+explicit_ids"
    elif manifest_paths:
        index.source_description = "manifest"
    else:
        index.source_description = "explicit_image_ids"
    return index


def _add_node(nodes: dict[str, dict[str, Any]], node: dict[str, Any]) -> None:
    node_id = node["id"]
    existing = nodes.get(node_id)
    if existing is None:
        nodes[node_id] = node
        return
    for key in ("aliases", "garment_types"):
        if key in node:
            merged = sorted({*existing.get(key, []), *node.get(key, [])})
            existing[key] = merged


def _add_edge(edges: dict[str, dict[str, Any]], edge: dict[str, Any]) -> None:
    edges.setdefault(edge["id"], edge)


def _edge_id(edge_type: str, source_id: str, target_id: str) -> str:
    return f"{edge_type}:{source_id}|{target_id}"


def _split_multi_value(raw: Any, separator: str = " / ") -> list[str]:
    if isinstance(raw, (list, tuple)):
        parts: list[str] = []
        for item in raw:
            parts.extend(_split_multi_value(item, separator))
        return parts
    text = str(raw).strip()
    if not text:
        return []
    if re.search(r"\s*/\s*", text):
        return [part.strip() for part in re.split(r"\s*/\s*", text) if part.strip()]
    return [part.strip() for part in text.split(separator.strip()) if part.strip()]


def _resolve_category(ontology: Ontology, garment_type: str, labels: dict[str, Any]) -> tuple[str, str, str]:
    """返回 (category_value, category_id, category_slug)。"""
    raw = labels.get("category")
    value = str(raw).strip() if raw is not None and str(raw).strip() else GARMENT_CATEGORY_NAMES[garment_type]
    default = GARMENT_CATEGORY_NAMES[garment_type]
    if value == default:
        return value, f"category:{garment_type}", CATEGORY_SLUGS.get(value, garment_type)
    slug = CATEGORY_SLUGS.get(value) or f"value_{_short_hash(_norm_surface(value))}"
    return value, f"category:{garment_type}:{slug}", slug


def _read_ontology_rules(rules_path: Path) -> dict[str, Any]:
    try:
        return json.loads(rules_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as exc:
        raise BuildError(f"平台规则 JSON 无法解析：{rules_path}: {exc}") from exc


def _compute_local_image_sha(image_url: str) -> str | None:
    """尝试从本地 /media 文件计算图片内容 hash；不存在时返回 None。"""
    if not image_url:
        return None
    candidates: list[Path] = []
    if image_url.startswith("/media/"):
        relative = image_url.removeprefix("/media/")
        candidates.append(REPO_ROOT / "apps" / "api" / "data" / "uploads" / relative)
    elif image_url.startswith("data/uploads/"):
        candidates.append(REPO_ROOT / "apps" / "api" / image_url)
    else:
        candidate = Path(image_url)
        if candidate.is_absolute():
            candidates.append(candidate)
    for path in candidates:
        try:
            if path.is_file():
                return _sha256_bytes(path.read_bytes())
        except OSError:
            continue
    return None


def _reject(
    rejected: list[dict[str, Any]],
    *,
    row_no: int,
    reason_code: str,
    source_file: str,
    source_sha256: str,
    manifest_sha256: str,
    extractor_version: str,
    ingested_at: str,
    product_id: Any = None,
    annotation_id: Any = None,
    image_id: Any = None,
    image_sha256: Any = None,
    matched_key: str | None = None,
    matched_test_record_id: str | None = None,
) -> None:
    rejected.append(
        {
            "log_id": f"reject:{source_sha256[:8]}:{row_no}",
            "source_file": source_file,
            "source_sha256": source_sha256,
            "source_row": row_no,
            "product_id": product_id,
            "annotation_id": annotation_id,
            "image_id": image_id,
            "image_sha256": image_sha256,
            "reason_code": reason_code,
            "matched_key": matched_key,
            "matched_test_record_id": matched_test_record_id,
            "manifest_sha256": manifest_sha256,
            "decided_at": ingested_at,
            "extractor_version": extractor_version,
        }
    )


def build_triples(
    input_path: Path,
    output_dir: Path,
    *,
    ontology_path: Path = DEFAULT_ONTOLOGY,
    rules_path: Path = DEFAULT_RULES,
    exclude_manifests: Iterable[Path] = (),
    exclude_image_id_groups: Iterable[list[str]] = (),
    extractor_version: str = DEFAULT_EXTRACTOR_VERSION,
    ingested_at: str | None = None,
    strict_evidence: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """执行一次完整构建并返回 stats 字典；dry_run 时不写输出文件。"""
    ontology = Ontology.load(ontology_path)
    try:
        raw = input_path.read_bytes()
    except OSError as exc:
        raise BuildError(f"输入 JSONL 不可读取：{input_path}: {exc}") from exc
    source_sha256 = _sha256_bytes(raw)
    try:
        source_text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BuildError(f"输入不是 UTF-8：{input_path}") from exc
    source_file = input_path.name
    if ingested_at is None:
        ingested_at = _now_iso_from_mtime(input_path)
    exclusion = _load_exclusion_index(exclude_manifests, exclude_image_id_groups)
    rules_data = _read_ontology_rules(rules_path)
    rules = rules_data.get("rules", []) if isinstance(rules_data, dict) else []
    rules_version = rules_data.get("schema_version") if isinstance(rules_data, dict) else None

    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}
    rejected: list[dict[str, Any]] = []
    accepted_rows = 0
    seen_signatures: dict[tuple[str, str], tuple[Any, ...]] = {}
    maybe_reject_kwargs = {
        "source_file": source_file,
        "source_sha256": source_sha256,
        "manifest_sha256": exclusion.manifest_sha256,
        "extractor_version": extractor_version,
        "ingested_at": ingested_at,
    }
    field_counts: dict[str, dict[str, int]] = {
        garment: {field_def["key"]: 0 for field_def in ontology.fields(garment)}
        for garment in SUPPORTED_GARMENTS
    }
    accepted_by_garment: dict[str, int] = {garment: 0 for garment in SUPPORTED_GARMENTS}
    label_counts = {
        "total": 0,
        "by_attribute": {},
        "by_status": {
            "canonical": 0,
            "alias": 0,
            "unmapped": 0,
            "ambiguous": 0,
            "other_placeholder": 0,
        },
    }
    evidence_fallbacks: dict[str, int] = {
        "annotation_id": 0,
        "reviewed_at": 0,
        "image_sha256": 0,
        "split": 0,
        "reviewer_or_labeler_missing": 0,
    }
    test_excluded = 0
    rows_seen = 0
    unknown_fields: set[str] = set()

    for row_no, raw_line in enumerate(source_text.splitlines(), 1):
        if not raw_line.strip():
            continue
        rows_seen += 1
        try:
            record = json.loads(raw_line)
        except json.JSONDecodeError:
            _reject(
                rejected,
                row_no=row_no,
                reason_code="INVALID_SOURCE_ROW",
                **maybe_reject_kwargs,
            )
            continue
        if not isinstance(record, dict):
            _reject(
                rejected,
                row_no=row_no,
                reason_code="INVALID_SOURCE_ROW",
                **maybe_reject_kwargs,
            )
            continue

        status = str(record.get("status") or record.get("annotation_status") or "").strip().lower()
        if status != "reviewed":
            _reject(
                rejected,
                row_no=row_no,
                reason_code="STATUS_NOT_REVIEWED",
                product_id=record.get("product_id"),
                annotation_id=record.get("annotation_id") or record.get("id"),
                **maybe_reject_kwargs,
            )
            continue

        product_id = str(record.get("product_id") or record.get("id") or "").strip()
        garment_type = str(record.get("garment_type") or "").strip()
        image_url = str(record.get("image_url") or "").strip()
        labels = record.get("labels")
        if not product_id or not garment_type or not image_url or not isinstance(labels, dict):
            _reject(
                rejected,
                row_no=row_no,
                reason_code="INVALID_SOURCE_ROW",
                product_id=product_id or None,
                annotation_id=record.get("annotation_id"),
                **maybe_reject_kwargs,
            )
            continue
        if garment_type not in SUPPORTED_GARMENTS:
            _reject(
                rejected,
                row_no=row_no,
                reason_code="UNSUPPORTED_GARMENT_TYPE",
                product_id=product_id,
                annotation_id=record.get("annotation_id"),
                **maybe_reject_kwargs,
            )
            continue

        dataset_type = str(record.get("dataset_type") or "").strip()
        if dataset_type != "annotation":
            _reject(
                rejected,
                row_no=row_no,
                reason_code="DATASET_TYPE_NOT_ANNOTATION",
                product_id=product_id,
                annotation_id=record.get("annotation_id"),
                matched_key=dataset_type or "missing",
                **maybe_reject_kwargs,
            )
            continue

        image_id = str(record.get("image_id") or f"image:{product_id}:main").strip()
        image_sha_input = str(record.get("image_sha256") or "").strip()
        local_image_sha = _compute_local_image_sha(image_url)
        image_sha256 = image_sha_input or local_image_sha or ""
        annotation_id = str(record.get("annotation_id") or "").strip()
        reviewer = str(record.get("reviewer") or "").strip()
        annotator = str(record.get("labeler") or record.get("annotator") or "").strip()
        reviewed_at = str(record.get("reviewed_at") or "").strip()
        raw_split = record.get("split")
        split = str(raw_split).strip().lower() if raw_split else ""
        source_updated_at = record.get("updated_at") or record.get("source_updated_at")

        candidates = {
            "image_sha256": image_sha256,
            "annotation_id": annotation_id,
            "image_id": image_id,
            "product_id": product_id,
            "sku": str(record.get("sku") or "").strip(),
            "image_url": image_url,
        }
        # 清单里有按 SHA 的排除项、但输入行没有 image_sha256：无法证明
        # 不是测试集，直接 fail-closed，不能 accepted 后 TEST_SET_MATCH=0。
        # 即使本地图片存在，也要求上游导出把真实 SHA 写进行里，避免脚本
        # 悄悄替输入补哈希；上游 /annotations/export 已写入真实图片 SHA。
        if not image_sha_input and exclusion.keys.get("image_sha256"):
            _reject(
                rejected,
                row_no=row_no,
                reason_code="IMAGE_HASH_UNAVAILABLE",
                product_id=product_id,
                annotation_id=annotation_id,
                image_id=image_id,
                matched_key="image_sha256",
                **maybe_reject_kwargs,
            )
            continue
        test_match = exclusion.match(candidates)
        if test_match is not None:
            test_excluded += 1
            key, value, record_id = test_match
            _reject(
                rejected,
                row_no=row_no,
                reason_code="TEST_SET_MATCH",
                product_id=product_id,
                annotation_id=annotation_id,
                image_id=image_id,
                image_sha256=image_sha256,
                matched_key=key,
                matched_test_record_id=record_id,
                **maybe_reject_kwargs,
            )
            continue

        missing_evidence: list[str] = []
        if not annotation_id:
            missing_evidence.append("annotation_id")
        if not reviewed_at:
            missing_evidence.append("reviewed_at")
        if not image_sha256:
            missing_evidence.append("image_sha256")
        if not split:
            missing_evidence.append("split")
        if missing_evidence:
            _reject(
                rejected,
                row_no=row_no,
                reason_code="EVIDENCE_INCOMPLETE",
                product_id=product_id,
                annotation_id=annotation_id or None,
                image_id=image_id,
                image_sha256=image_sha256,
                matched_key=",".join(missing_evidence),
                **maybe_reject_kwargs,
            )
            continue
        if split not in ALLOWED_SPLITS:
            _reject(
                rejected,
                row_no=row_no,
                reason_code="SPLIT_NOT_ALLOWED",
                product_id=product_id,
                annotation_id=annotation_id,
                image_id=image_id,
                image_sha256=image_sha256,
                **maybe_reject_kwargs,
            )
            continue
        if not reviewer or not annotator or reviewer == annotator:
            _reject(
                rejected,
                row_no=row_no,
                reason_code="SELF_REVIEW_OR_MISSING_REVIEWER",
                product_id=product_id,
                annotation_id=annotation_id,
                image_id=image_id,
                image_sha256=image_sha256,
                matched_key=(
                    "missing_reviewer"
                    if not reviewer
                    else ("missing_annotator" if not annotator else "self_review")
                ),
                **maybe_reject_kwargs,
            )
            continue

        field_defs = ontology.fields(garment_type)
        category_value, category_id, _category_slug = _resolve_category(ontology, garment_type, labels)
        resolutions: list[Resolution] = []
        for field_def in field_defs:
            key = field_def["key"]
            if key == "category":
                if labels.get("category") is not None and str(labels.get("category")).strip():
                    field_counts[garment_type][key] += 1
                continue
            raw_value = labels.get(key)
            if raw_value is None or str(raw_value).strip() == "":
                continue
            field_counts[garment_type][key] += 1
            if field_def.get("multi_select"):
                parts = _split_multi_value(raw_value, field_def.get("separator", " / "))
            else:
                parts = [str(raw_value).strip()]
            for part in parts:
                if not part:
                    continue
                resolution = ontology.resolve(garment_type, key, part)
                resolutions.append(resolution)
                label_counts["total"] += 1
                label_counts["by_attribute"][key] = label_counts["by_attribute"].get(key, 0) + 1
                status_key = resolution.edge_status
                if status_key in label_counts["by_status"]:
                    label_counts["by_status"][status_key] += 1
        for key in labels:
            if (
                key not in {field["key"] for field in field_defs}
                and key not in OPTIONAL_ANNOTATION_KEYS
            ):
                unknown_fields.add(key)

        signature = tuple(
            sorted(
                (res.attribute_key, res.node_id, res.canonical)
                for res in resolutions
                if not res.ambiguous
            )
        ) + (("__category__", category_id, category_value),)
        seen_key = (product_id, image_id)
        previous = seen_signatures.get(seen_key)
        if previous is not None and previous != signature:
            _reject(
                rejected,
                row_no=row_no,
                reason_code="CONFLICTING_LABELS",
                product_id=product_id,
                annotation_id=annotation_id,
                image_id=image_id,
                image_sha256=image_sha256,
                **maybe_reject_kwargs,
            )
            continue
        seen_signatures[seen_key] = signature
        accepted_rows += 1
        accepted_by_garment[garment_type] += 1

        provenance = {
            "annotation_id": annotation_id,
            "annotation_status": "reviewed",
            "product_id": product_id,
            "image_id": image_id,
            "image_sha256": image_sha256,
            "annotator": annotator,
            "reviewer": reviewer,
            "reviewed_at": reviewed_at,
            "source_file": source_file,
            "source_row": row_no,
            "source_sha256": source_sha256,
            "split": split,
            "manifest_sha256": exclusion.manifest_sha256,
            "extractor_version": extractor_version,
            "ingested_at": ingested_at,
        }
        product_provenance = {
            "product_id": product_id,
            "split": split,
            "manifest_sha256": exclusion.manifest_sha256,
            "extractor_version": extractor_version,
            "ingested_at": ingested_at,
            "source_table": "products",
            "source_column": "",
        }
        if source_updated_at:
            product_provenance["source_updated_at"] = str(source_updated_at)

        annotation_node: dict[str, Any] = {
            "id": f"annotation:{annotation_id}",
            "type": "Annotation",
            "name": annotation_id,
            "aliases": [],
            "category": "annotation",
            "source": SOURCE_ANNOTATION,
            "confidence": "reviewed",
            "value": annotation_id,
            "annotation_id": annotation_id,
            "product_id": product_id,
            "image_id": image_id,
            "image_sha256": image_sha256,
            "annotator": annotator,
            "reviewer": reviewer,
            "reviewed_at": reviewed_at,
            "annotation_status": "reviewed",
            "source_file": source_file,
            "source_row": row_no,
            "source_sha256": source_sha256,
            "split": split,
            "manifest_sha256": exclusion.manifest_sha256,
            "extractor_version": extractor_version,
            "ingested_at": ingested_at,
            "provenance": provenance,
        }
        for optional_key in ("annotator_id", "reviewer_id", "notes", "review_note"):
            if record.get(optional_key) is not None:
                annotation_node[optional_key] = record[optional_key]
        if source_updated_at:
            annotation_node["source_updated_at"] = str(source_updated_at)
        _add_node(nodes, annotation_node)

        product_node: dict[str, Any] = {
            "id": f"product:{product_id}",
            "type": "Product",
            "name": product_id,
            "aliases": sorted(
                {
                    *( [product_id] if product_id else [] ),
                    *([str(record.get("sku")).strip()] if record.get("sku") else []),
                }
            ),
            "category": garment_type,
            "source": SOURCE_ANNOTATION,
            "confidence": "reviewed",
            "value": product_id,
            "sku": str(record.get("sku") or ""),
            "title": str(record.get("title") or ""),
            "garment_type": garment_type,
            "market_region": record.get("market_region") or "GLOBAL",
            "origin_country": record.get("origin_country"),
            "source_table": "products",
        }
        _add_node(nodes, product_node)

        image_node: dict[str, Any] = {
            "id": image_id,
            "type": "Image",
            "name": f"{product_id} 主图",
            "aliases": [],
            "category": "main",
            "source": SOURCE_ANNOTATION,
            "confidence": "reviewed",
            "value": image_url,
            "image_url": image_url,
            "image_kind": "main",
            "product_id": product_id,
            "image_id": image_id,
            "image_sha256": image_sha256,
            "annotation_id": annotation_id,
            "annotator": annotator,
            "reviewer": reviewer,
            "reviewed_at": reviewed_at,
        }
        for optional_key in ("width_px", "height_px"):
            if record.get(optional_key) is not None:
                image_node[optional_key] = record[optional_key]
        _add_node(nodes, image_node)

        category_node: dict[str, Any] = {
            "id": category_id,
            "type": "Category",
            "name": category_value,
            "aliases": sorted(set(GARMENT_ALIASES.get(garment_type, [garment_type]) + [garment_type])),
            "category": garment_type,
            "source": SOURCE_MANUAL,
            "confidence": "reviewed",
            "value": category_value,
            "garment_type": garment_type,
        }
        _add_node(nodes, category_node)

        for edge_type, source_id, target_id, extra in (
            ("PRODUCT_HAS_IMAGE", f"product:{product_id}", image_id,
             {"image_kind": "main", "provenance": provenance, "derivation": "product_profile"}),
            ("PRODUCT_HAS_CATEGORY", f"product:{product_id}", category_id,
             {"garment_type": garment_type, "provenance": provenance, "derivation": "annotation_label"}),
            ("ANNOTATION_REFERENCES_IMAGE", f"annotation:{annotation_id}", image_id,
             {"provenance": provenance, "derivation": "annotation_label"}),
            ("ANNOTATION_ABOUT_PRODUCT", f"annotation:{annotation_id}", f"product:{product_id}",
             {"provenance": provenance, "derivation": "annotation_label"}),
        ):
            _add_edge(
                edges,
                {
                    "id": _edge_id(edge_type, source_id, target_id),
                    "type": edge_type,
                    "from": source_id,
                    "to": target_id,
                    "source": SOURCE_ANNOTATION,
                    "confidence": "reviewed",
                    **extra,
                },
            )

        attribute_ids: dict[str, str] = {}
        for field_def in field_defs:
            key = field_def["key"]
            if key == "category":
                continue
            attribute_id = field_def.get("attribute_id") or f"attribute:{key}"
            attribute_ids[key] = attribute_id
            _add_node(
                nodes,
                {
                    "id": attribute_id,
                    "type": "Attribute",
                    "name": field_def.get("label", key),
                    "aliases": [],
                    "category": key,
                    "source": SOURCE_MANUAL,
                    "confidence": "reviewed",
                    "value": key,
                    "garment_types": [garment_type],
                },
            )
            _add_edge(
                edges,
                {
                    "id": _edge_id("CATEGORY_HAS_ATTRIBUTE", category_id, attribute_id),
                    "type": "CATEGORY_HAS_ATTRIBUTE",
                    "from": category_id,
                    "to": attribute_id,
                    "garment_type": garment_type,
                    "source": SOURCE_MANUAL,
                    "confidence": "reviewed",
                },
            )

        craft_slug: str | None = None
        material_slug: str | None = None
        for resolution in resolutions:
            if resolution.ambiguous:
                continue
            key = resolution.attribute_key
            attribute_id = attribute_ids.get(key) or f"attribute:{key}"
            av_node: dict[str, Any] = {
                "id": resolution.node_id,
                "type": "AttributeValue",
                "name": resolution.canonical,
                "aliases": sorted(set(resolution.aliases)),
                "category": key,
                "source": SOURCE_MANUAL if resolution.node_alias_status != "unmapped" else SOURCE_ANNOTATION,
                "confidence": "reviewed",
                "value": resolution.canonical,
                "attribute_key": key,
                "alias_status": resolution.node_alias_status,
                "normalized": resolution.normalized,
                "garment_types": [garment_type],
            }
            if resolution.is_placeholder:
                av_node["is_placeholder"] = True
            _add_node(nodes, av_node)
            _add_edge(
                edges,
                {
                    "id": _edge_id("IMAGE_SHOWS_ATTRIBUTE_VALUE", image_id, resolution.node_id),
                    "type": "IMAGE_SHOWS_ATTRIBUTE_VALUE",
                    "from": image_id,
                    "to": resolution.node_id,
                    "attribute_key": key,
                    "source": SOURCE_ANNOTATION,
                    "confidence": "reviewed",
                    "derivation": "annotation_label",
                    "alias_status": resolution.edge_status,
                    "provenance": provenance,
                },
            )
            _add_edge(
                edges,
                {
                    "id": _edge_id("ATTRIBUTE_VALUE_BELONGS_TO_ATTRIBUTE", resolution.node_id, attribute_id),
                    "type": "ATTRIBUTE_VALUE_BELONGS_TO_ATTRIBUTE",
                    "from": resolution.node_id,
                    "to": attribute_id,
                    "attribute_key": key,
                    "source": SOURCE_MANUAL,
                    "confidence": "reviewed",
                    "derivation": "controlled_vocab",
                },
            )

            node_type = {
                "fabric": "Material",
                "craft": "Craft",
                "style": "Style",
                "selling_points": "SellingPoint",
            }.get(key)
            if node_type:
                prefix = {
                    "Material": "material",
                    "Craft": "craft",
                    "Style": "style",
                    "SellingPoint": "selling_point",
                }[node_type]
                semantic_id = f"{prefix}:{resolution.slug}"
                semantic_node: dict[str, Any] = {
                    "id": semantic_id,
                    "type": node_type,
                    "name": resolution.canonical,
                    "aliases": sorted(set(resolution.aliases)),
                    "category": prefix,
                    "source": SOURCE_MANUAL if resolution.node_alias_status != "unmapped" else SOURCE_ANNOTATION,
                    "confidence": "reviewed",
                    "value": resolution.canonical,
                    "garment_types": [garment_type],
                }
                if resolution.is_placeholder:
                    semantic_node["is_placeholder"] = True
                    # 其他占位值只保留 AV，不生成卖点/工艺等语义节点。
                    continue
                _add_node(nodes, semantic_node)
                if key == "craft":
                    craft_slug = resolution.slug
                elif key == "fabric":
                    material_slug = resolution.slug
                elif key == "selling_points":
                    _add_edge(
                        edges,
                        {
                            "id": _edge_id("ATTRIBUTE_VALUE_IMPLIES_SELLING_POINT", resolution.node_id, semantic_id),
                            "type": "ATTRIBUTE_VALUE_IMPLIES_SELLING_POINT",
                            "from": resolution.node_id,
                            "to": semantic_id,
                            "source": SOURCE_ANNOTATION,
                            "confidence": "reviewed",
                            "derivation": "annotation_label",
                            "provenance": provenance,
                        },
                    )

        if craft_slug and material_slug:
            link = CRAFT_MATERIAL_LINKS.get((craft_slug, material_slug))
            if link:
                knowledge_chunk_id, note = link
                _add_edge(
                    edges,
                    {
                        "id": _edge_id(
                            "CRAFT_USES_MATERIAL",
                            f"craft:{craft_slug}",
                            f"material:{material_slug}",
                        ),
                        "type": "CRAFT_USES_MATERIAL",
                        "from": f"craft:{craft_slug}",
                        "to": f"material:{material_slug}",
                        "source": SOURCE_KNOWLEDGE,
                        "confidence": "interpreted",
                        "derivation": "knowledge_seed",
                        "knowledge_chunk_id": knowledge_chunk_id,
                        "notes": note,
                    },
                )

        origin_country = str(record.get("origin_country") or "").strip()
        if origin_country:
            origin_id = origin_country if origin_country.startswith("origin:") else f"origin:{origin_country}"
            origin_value = origin_country.removeprefix("origin:")
            origin_name = ORIGIN_NAMES.get(origin_value, origin_value)
            _add_node(
                nodes,
                {
                    "id": origin_id,
                    "type": "Origin",
                    "name": origin_name,
                    "aliases": sorted({origin_value, origin_name}),
                    "category": "origin",
                    "source": SOURCE_MANUAL,
                    "confidence": "reviewed",
                    "value": origin_value,
                    "origin_country": origin_value,
                },
            )
            origin_provenance = dict(product_provenance)
            origin_provenance["source_column"] = "origin_country"
            _add_edge(
                edges,
                {
                    "id": _edge_id("PRODUCT_HAS_ORIGIN", f"product:{product_id}", origin_id),
                    "type": "PRODUCT_HAS_ORIGIN",
                    "from": f"product:{product_id}",
                    "to": origin_id,
                    "origin_country": origin_value,
                    "source": SOURCE_PRODUCT,
                    "confidence": "reviewed",
                    "derivation": "product_profile",
                    "provenance": origin_provenance,
                },
            )

        market_region = str(record.get("market_region") or "").strip().upper()
        if market_region and market_region != "GLOBAL":
            platform = str(record.get("platform") or "tiktok").strip().lower()
            market_id = f"market:{platform}:{market_region}"
            market_name = self_market_name(ontology, platform, market_region)
            _add_node(
                nodes,
                {
                    "id": market_id,
                    "type": "Market",
                    "name": market_name,
                    "aliases": sorted(
                        {
                            market_region,
                            ontology.market_names.get(market_region, market_region),
                            MARKET_ENGLISH.get(market_region, market_region),
                        }
                    ),
                    "category": "target_market",
                    "source": SOURCE_MANUAL,
                    "confidence": "reviewed",
                    "value": market_region,
                    "platform": platform,
                    "market_region": market_region,
                },
            )
            market_provenance = dict(product_provenance)
            market_provenance["source_column"] = "market_region"
            _add_edge(
                edges,
                {
                    "id": _edge_id("PRODUCT_TARGETS_MARKET", f"product:{product_id}", market_id),
                    "type": "PRODUCT_TARGETS_MARKET",
                    "from": f"product:{product_id}",
                    "to": market_id,
                    "market_region": market_region,
                    "source": SOURCE_PRODUCT,
                    "confidence": "reviewed",
                    "derivation": "product_profile",
                    "provenance": market_provenance,
                },
            )
            if platform == "tiktok":
                for rule in rules:
                    if not isinstance(rule, dict):
                        continue
                    regions = rule.get("regions_applicable") or []
                    if market_region not in regions:
                        continue
                    rule_key = str(rule.get("rule_id") or "")
                    if not rule_key:
                        continue
                    rule_node_id = f"rule:{platform}:{rule_key}"
                    rule_category = str(rule.get("category") or "")
                    _add_node(
                        nodes,
                        {
                            "id": rule_node_id,
                            "type": "Rule",
                            "name": str(rule.get("title") or rule_key),
                            "aliases": [],
                            "category": rule_category,
                            "source": SOURCE_RULE,
                            "confidence": str(rule.get("confidence") or "pending"),
                            "value": rule_key,
                            "platform": platform,
                            "rule_category": rule_category,
                            "level": str(rule.get("level") or "warn"),
                            "regions_applicable": regions,
                            "source_url": str(rule.get("source_url") or ""),
                            "effective_date": str(rule.get("effective_date") or ""),
                            "last_verified": str(rule.get("last_verified") or ""),
                            "region": rule.get("region"),
                            "source_title": rule.get("source_title"),
                            "source_section": rule.get("source_section"),
                            "source_quote": rule.get("source_quote"),
                        },
                    )
                    _add_edge(
                        edges,
                        {
                            "id": _edge_id("MARKET_HAS_RULE", market_id, rule_node_id),
                            "type": "MARKET_HAS_RULE",
                            "from": market_id,
                            "to": rule_node_id,
                            "platform": platform,
                            "source_url": str(rule.get("source_url") or ""),
                            "last_verified": str(rule.get("last_verified") or ""),
                            "source_rule_id": rule_key,
                            "regions_applicable": regions,
                            "source": SOURCE_RULE,
                            "confidence": str(rule.get("confidence") or "pending"),
                            "derivation": "rule_source",
                        },
                    )

    node_list = sorted(nodes.values(), key=lambda node: (node["type"], node["id"]))
    edge_list = sorted(edges.values(), key=lambda edge: (edge["type"], edge["id"]))
    nodes_by_type: dict[str, int] = {}
    for node in node_list:
        nodes_by_type[node["type"]] = nodes_by_type.get(node["type"], 0) + 1
    edges_by_type: dict[str, int] = {}
    for edge in edge_list:
        edges_by_type[edge["type"]] = edges_by_type.get(edge["type"], 0) + 1

    field_coverage: dict[str, dict[str, dict[str, Any]]] = {}
    for garment in SUPPORTED_GARMENTS:
        total = accepted_by_garment.get(garment, 0)
        garment_coverage: dict[str, dict[str, Any]] = {}
        for field_key, present in field_counts.get(garment, {}).items():
            garment_coverage[field_key] = {
                "present": present,
                "rows": total,
                "rate": round(present / total, 4) if total else 0.0,
            }
        field_coverage[garment] = garment_coverage

    rejected_reasons: dict[str, int] = {}
    for item in rejected:
        reason = item["reason_code"]
        rejected_reasons[reason] = rejected_reasons.get(reason, 0) + 1

    stats: dict[str, Any] = {
        "format": "bugu-kg-extraction-stats",
        "schema_version": "1.0",
        "source_file": source_file,
        "source_sha256": source_sha256,
        "manifest_sha256": exclusion.manifest_sha256,
        "manifest_source": exclusion.source_description,
        "extractor_version": extractor_version,
        "ingested_at": ingested_at,
        "ontology_schema_version": ontology.schema_version,
        "platform_rules_version": rules_version,
        "rows_seen": rows_seen,
        "rows_accepted": accepted_rows,
        "rows_rejected": len(rejected),
        "rejected_reasons": rejected_reasons,
        "rejected": rejected,
        "node_count": len(node_list),
        "edge_count": len(edge_list),
        "nodes_by_type": nodes_by_type,
        "edges_by_type": edges_by_type,
        "label_counts": label_counts,
        "field_coverage": field_coverage,
        "evidence_fallbacks": evidence_fallbacks,
        "test_exclusion": {
            "matched_rows": test_excluded,
            "manifest_sha256": exclusion.manifest_sha256,
            "manifest_source": exclusion.source_description,
        },
        "unknown_fields": sorted(unknown_fields),
    }

    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
        try:
            with (output_dir / "nodes.jsonl").open("w", encoding="utf-8") as handle:
                for node in node_list:
                    handle.write(json.dumps(node, ensure_ascii=False, sort_keys=True) + "\n")
            with (output_dir / "edges.jsonl").open("w", encoding="utf-8") as handle:
                for edge in edge_list:
                    handle.write(json.dumps(edge, ensure_ascii=False, sort_keys=True) + "\n")
            (output_dir / "stats.json").write_text(
                json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            raise BuildError(f"输出目录不可写：{output_dir}: {exc}") from exc
    return stats


def self_market_name(ontology: Ontology, platform: str, region: str) -> str:
    """生成 Market 节点显示名；TikTok 使用“TikTok Shop 印尼”风格。"""
    name = ontology.market_names.get(region) or MARKET_ENGLISH.get(region, region)
    return f"TikTok Shop {name}" if platform == "tiktok" else f"{platform} {name}"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="把 reviewed 标注 JSONL 构建为知识图谱节点/边 JSONL",
    )
    parser.add_argument("input", nargs="?", help="reviewed JSONL 输入文件")
    parser.add_argument("--input", dest="input_option", help="同上，命名参数形式")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="输出目录")
    parser.add_argument("--ontology", default=str(DEFAULT_ONTOLOGY), help="ontology.json 路径")
    parser.add_argument("--rules", default=str(DEFAULT_RULES), help="平台规则 JSON 路径")
    parser.add_argument(
        "--exclude-manifest",
        "--manifest",
        dest="exclude_manifests",
        action="append",
        default=[],
        help="冻结测试集清单（JSON 或 JSONL）；可重复",
    )
    parser.add_argument(
        "--exclude-image-ids",
        dest="exclude_image_ids",
        nargs="+",
        action="append",
        default=None,
        help="显式排除的图片/商品 ID（空格或逗号分隔）；传空字符串表示明确无排除",
    )
    parser.add_argument("--extractor-version", default=DEFAULT_EXTRACTOR_VERSION)
    parser.add_argument("--ingested-at", default=None, help="固定 ingested_at（ISO8601）；默认取输入文件 mtime")
    parser.add_argument(
        "--strict-evidence",
        action="store_true",
        default=True,
        help="已默认开启；保留该参数仅为兼容旧调用（不接受关闭证据链校验）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印统计，不写输出文件")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    input_name = args.input_option or args.input
    if not input_name:
        parser.error("必须提供输入 JSONL 文件（位置参数或 --input）")
    if args.exclude_manifests is None:
        args.exclude_manifests = []
    id_groups = args.exclude_image_ids if args.exclude_image_ids is not None else []
    try:
        stats = build_triples(
            Path(input_name),
            Path(args.output_dir),
            ontology_path=Path(args.ontology),
            rules_path=Path(args.rules),
            exclude_manifests=[Path(item) for item in args.exclude_manifests],
            exclude_image_id_groups=id_groups,
            extractor_version=args.extractor_version,
            ingested_at=args.ingested_at,
            strict_evidence=True,
            dry_run=args.dry_run,
        )
    except BuildError as exc:
        print(f"build_triples: {exc}", file=sys.stderr)
        return 2
    if args.dry_run:
        print(json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            f"build_triples: rows={stats['rows_seen']} accepted={stats['rows_accepted']} "
            f"rejected={stats['rows_rejected']} nodes={stats['node_count']} "
            f"edges={stats['edge_count']} -> {args.output_dir}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
