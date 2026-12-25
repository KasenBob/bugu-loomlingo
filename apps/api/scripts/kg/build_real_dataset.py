#!/usr/bin/env python3
"""把生产 reviewed 标注转成 BERT KG 训练语料（模板化文本 + 实体/关系）。

输出到 data/kg/real-dataset-2026-12-25/（默认不入 Git）。
每个 garment 30 条：按 annotation_id 哈希排序，3 条 dev、3 条 test、24 条 train。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "data/kg/reviewed-2026-12-25/annotations.jsonl"
OUT = ROOT / "data/kg/real-dataset-2026-12-25"
ONTOLOGY = ROOT / "apps/api/app/data/kg/ontology.json"
REL_BY_TYPE = {
    "Craft": "HAS_CRAFT", "Cup": "HAS_CUP", "Strap": "HAS_STRAP",
    "Fabric": "HAS_FABRIC", "Trim": "HAS_TRIM", "Feature": "HAS_FEATURE",
    "Scenario": "SUITABLE_FOR", "Fit": "HAS_FIT", "Gusset": "HAS_GUSSET",
}
SCENARIOS = {"通勤", "运动", "居家", "休闲", "度假", "日常", "旅行"}


def split_values(value: Any, sep: str = r"\s*[/、,，+＋]\s*") -> list[str]:
    text = str(value or "").strip()
    if not text:
        return []
    return [x.strip() for x in re.split(sep, text) if x.strip()]


class Builder:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.entities: list[dict[str, Any]] = []
        self.omitted: list[str] = []

    def literal(self, text: str) -> None:
        self.parts.append(text)

    def entity(self, key: str, etype: str, text: str) -> None:
        if not text or text == "其他" or any(e["text"] == text for e in self.entities):
            if text == "其他":
                self.omitted.append(key)
            return
        start = sum(len(x) for x in self.parts)
        self.parts.append(text)
        self.entities.append({
            "id": f"e{len(self.entities) + 1}", "type": etype,
            "text": text, "start": start, "end": start + len(text),
        })

    def build(self, record_id: str, row: dict[str, Any], split: str) -> dict[str, Any]:
        text = "".join(self.parts)
        key_by_text = {}
        relations = []
        for ent in self.entities:
            if ent["type"] == "Product":
                key_by_text[ent["id"]] = "product"
        for ent in self.entities:
            if ent["type"] == "Product":
                continue
            rel = REL_BY_TYPE[ent["type"]]
            relations.append({"head": "e1", "relation": rel, "tail": ent["id"]})
        return {
            "id": record_id, "product_id": row["product_id"],
            "annotation_id": row["annotation_id"], "garment_type": row["garment_type"],
            "text": text, "entities": self.entities, "relations": relations,
            "split": split, "source": "real", "omitted_other_fields": sorted(set(self.omitted)),
        }


def make_record(row: dict[str, Any], idx: int, split: str) -> dict[str, Any]:
    labels = row.get("labels", {})
    gt = row["garment_type"]
    b = Builder()
    prefix = ["这款", "看这款", "商品信息："][idx % 3]
    b.literal(prefix)
    b.entity("product", "Product", str(labels.get("category") or {"bra":"文胸","women_panty":"女裤","men_panty":"男裤"}.get(gt,"商品")))

    # 腰型/版型（女裤、男裤）；都放进 Fit，腰型是 Fit 的一个子类。
    waist = str(labels.get("waist_type") or "").strip()
    fit = str(labels.get("fit") or "").strip()
    if waist:
        b.literal("，腰型为")
        b.entity("waist_type", "Fit", waist)
    if fit:
        b.literal("，版型为")
        b.entity("fit", "Fit", fit)

    cup = str(labels.get("cup") or "").strip()
    if cup:
        b.literal("，杯型为")
        b.entity("cup", "Cup", cup)
    strap = str(labels.get("strap") or "").strip()
    if strap:
        b.literal("，肩带为")
        b.entity("strap", "Strap", strap)
    lace = str(labels.get("lace") or "").strip()
    if lace:
        b.literal("，花边为")
        b.entity("lace", "Trim", lace)

    crafts = split_values(labels.get("craft"))
    if crafts:
        b.literal("，采用")
        for i, craft in enumerate(crafts):
            if i: b.literal("、")
            b.entity(f"craft{i}", "Craft", craft)
        b.literal("工艺")

    fabric = str(labels.get("material_composition") or labels.get("fabric") or "").strip()
    if fabric:
        b.literal("，面料为")
        b.entity("fabric", "Fabric", fabric)

    gusset = str(labels.get("gusset") or "").strip()
    if gusset:
        b.literal("，裆部为")
        b.entity("gusset", "Gusset", gusset)

    style = str(labels.get("style") or "").strip()
    if style:
        if style in SCENARIOS:
            b.literal("，适合")
            b.entity("scenario", "Scenario", style)
        else:
            b.literal("，风格偏")
            b.entity("style_feature", "Feature", style)

    points = split_values(labels.get("selling_points"))
    if points:
        b.literal("，主打")
        for i, point in enumerate(points):
            if i: b.literal("、")
            b.entity(f"feature{i}", "Feature", point)
    b.literal("。")
    return b.build(f"kg-real-{idx:03d}", row, split)


def main() -> None:
    rows = [json.loads(x) for x in SRC.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_gt: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_gt[row["garment_type"]].append(row)
    outputs: dict[str, list[dict[str, Any]]] = {"train": [], "dev": [], "test": []}
    for gt, group in by_gt.items():
        group = sorted(group, key=lambda r: hashlib.sha256(r["annotation_id"].encode()).hexdigest())
        for i, row in enumerate(group):
            split = "dev" if i < 3 else "test" if i < 6 else "train"
            outputs[split].append(make_record(row, len(outputs[split]), split))
    # 合并后按 id 稳定排序
    for split in outputs:
        outputs[split].sort(key=lambda r: r["id"])
    OUT.mkdir(parents=True, exist_ok=True)
    for split, records in outputs.items():
        (OUT / f"{split}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
            encoding="utf-8")
    # 基本校验
    from importlib.util import spec_from_file_location, module_from_spec
    spec = spec_from_file_location("common", ROOT / "apps/api/scripts/kg/kg_model_common.py")
    common = module_from_spec(spec); spec.loader.exec_module(common)
    for split, records in outputs.items():
        for r in records:
            common.char_bio_tags(r["text"], r["entities"])
            if not (20 <= len(r["text"]) <= 300):
                raise SystemExit(f"text length out of range: {r['id']} {len(r['text'])}")
            for rel in r["relations"]:
                ids = {e["id"] for e in r["entities"]}
                assert rel["head"] in ids and rel["tail"] in ids
    manifest = {
        "source": str(SRC.relative_to(ROOT)), "source_sha256": hashlib.sha256(SRC.read_bytes()).hexdigest(),
        "output": str(OUT.relative_to(ROOT)), "total": sum(len(v) for v in outputs.values()),
        "splits": {k: len(v) for k, v in outputs.items()},
        "by_garment_type": {k: len(v) for k, v in by_gt.items()},
        "split_policy": "per garment: sort by sha256(annotation_id); first 3 dev, next 3 test, rest train",
        "template_note": "text is generated from reviewed labels; optional '其他' values are omitted as entities; material_composition preferred over fabric",
        "entity_counts": dict(Counter(e["type"] for v in outputs.values() for r in v for e in r["entities"])),
        "relation_counts": dict(Counter(x["relation"] for v in outputs.values() for r in v for x in r["relations"])),
        "records_with_omitted_other": sum(bool(r["omitted_other_fields"]) for v in outputs.values() for r in v),
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
