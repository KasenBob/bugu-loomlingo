"""知识图谱三元组构建脚本的单元测试。

覆盖 t98 的验收点：reviewed 过滤、别名归一、未知值、测试集排除、
空输入、稳定幂等输出、证据链与主要关系边。
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "kg" / "build_triples.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("kg_build_triples", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


kg = _load_script()


def _record(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "product_id": "p1",
        "sku": "SKU1",
        "title": "无痕文胸",
        "image_url": "/media/p1.jpg",
        "garment_type": "bra",
        "dataset_type": "annotation",
        "labels": {
            "category": "文胸",
            "cup": "无钢圈",
            "strap": "固定",
            "lace": "蕾丝",
            "fabric": "锦纶/氨纶",
            "craft": "无钢圈",
            "style": "通勤",
            "selling_points": "透气",
        },
        "labeler": "alice",
        "reviewer": "bob",
        "status": "reviewed",
        "updated_at": "2026-12-14T10:00:00+00:00",
        "annotation_id": "a1",
        "reviewed_at": "2026-12-14T10:01:00+00:00",
        "image_sha256": "1" * 64,
        "split": "train",
    }
    record.update(overrides)
    return record


def _write_jsonl(path: Path, records: list[dict[str, Any] | str]) -> None:
    lines = [
        item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        for item in records
    ]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def _run(
    tmp_path: Path,
    records: list[dict[str, Any] | str],
    *,
    manifest_records: list[dict[str, Any]] | None = None,
    image_ids: list[str] | None = None,
    name: str = "in.jsonl",
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], Path]:
    input_path = tmp_path / name
    _write_jsonl(input_path, records)
    output_dir = tmp_path / f"out-{name}"
    manifests: list[Path] = []
    if manifest_records is not None:
        manifest = tmp_path / f"manifest-{name}.json"
        manifest.write_text(
            json.dumps({"records": manifest_records}, ensure_ascii=False),
            encoding="utf-8",
        )
        manifests = [manifest]
    groups = [image_ids] if image_ids is not None else []
    stats = kg.build_triples(
        input_path,
        output_dir,
        exclude_manifests=manifests,
        exclude_image_id_groups=groups,
    )
    nodes = [
        json.loads(line)
        for line in (output_dir / "nodes.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    edges = [
        json.loads(line)
        for line in (output_dir / "edges.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    return stats, nodes, edges, output_dir


def _node_map(nodes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {node["id"]: node for node in nodes}


def test_reviewed_filter_provenance_and_ordering(tmp_path: Path) -> None:
    rows = [
        _record(product_id="p1", annotation_id="a1"),
        _record(product_id="p2", annotation_id="a2", status="draft", image_url="/media/p2.jpg"),
        _record(product_id="p3", annotation_id="a3", status="submitted", image_url="/media/p3.jpg"),
    ]
    stats, nodes, edges, _ = _run(tmp_path, rows, image_ids=[""])
    assert stats["rows_seen"] == 3
    assert stats["rows_accepted"] == 1
    assert stats["rows_rejected"] == 2
    assert stats["rejected_reasons"] == {"STATUS_NOT_REVIEWED": 2}

    by_id = _node_map(nodes)
    annotation = by_id["annotation:a1"]
    assert annotation["source"] == "annotation_jsonl"
    assert annotation["confidence"] == "reviewed"
    assert annotation["annotation_status"] == "reviewed"
    assert annotation["annotator"] == "alice"
    assert annotation["reviewer"] == "bob"
    assert annotation["reviewed_at"] == "2026-12-14T10:01:00+00:00"
    assert annotation["provenance"]["annotation_id"] == "a1"
    assert annotation["provenance"]["manifest_sha256"] == stats["manifest_sha256"]
    assert annotation["provenance"]["source_row"] == 1

    assert [(node["type"], node["id"]) for node in nodes] == sorted(
        (node["type"], node["id"]) for node in nodes
    )
    image_edge = next(
        edge
        for edge in edges
        if edge["type"] == "IMAGE_SHOWS_ATTRIBUTE_VALUE"
        and edge["attribute_key"] == "cup"
    )
    assert image_edge["source"] == "annotation_jsonl"
    assert image_edge["confidence"] == "reviewed"
    assert image_edge["provenance"]["annotation_id"] == "a1"
    assert image_edge["attribute_key"] == "cup"


def test_alias_normalization_unknown_value_and_selling_points(tmp_path: Path) -> None:
    labels = {
        "category": "文胸",
        "cup": "无刚圈",
        "strap": "固定",
        "lace": "无痕冰丝花边",
        "fabric": "锦纶 82% / 氨纶 18%",
        "craft": "无钢圈",
        "style": "通勤",
        "selling_points": "无痕 / 透气 / 其他",
    }
    stats, nodes, edges, _ = _run(
        tmp_path,
        [_record(labels=labels)],
        image_ids=[""],
    )
    by_id = _node_map(nodes)
    cup = by_id["av:cup:no_underwire"]
    craft = by_id["av:craft:no_underwire"]
    assert cup["name"] == "无钢圈"
    assert "无刚圈" in cup["aliases"]
    assert craft["name"] == "无钢圈"
    assert cup["id"] != craft["id"]
    assert by_id["av:lace:seamless_ice_silk"]["name"] == "无痕冰丝"
    assert "无痕冰丝花边" in by_id["av:lace:seamless_ice_silk"]["aliases"]

    unknown = [node for node in nodes if node["type"] == "AttributeValue"
               and node["attribute_key"] == "fabric"][0]
    assert unknown["name"] == "锦纶 82% / 氨纶 18%"
    assert unknown["alias_status"] == "unmapped"
    assert unknown["normalized"] is False
    assert unknown["id"].startswith("av:fabric:unmapped:")

    assert "av:selling_points:seamless" in by_id
    assert "av:selling_points:breathable" in by_id
    other = by_id["av:selling_points:other"]
    assert other["is_placeholder"] is True
    assert other["alias_status"] == "other_placeholder"
    selling_nodes = {node["id"] for node in nodes if node["type"] == "SellingPoint"}
    assert "selling_point:seamless" in selling_nodes
    assert "selling_point:breathable" in selling_nodes
    assert "selling_point:other" not in selling_nodes
    # 归一化命中计入 alias，未知值计入 unmapped。
    assert stats["label_counts"]["by_status"]["alias"] >= 2
    assert stats["label_counts"]["by_status"]["unmapped"] == 1
    assert any(
        edge["type"] == "IMAGE_SHOWS_ATTRIBUTE_VALUE"
        and edge["attribute_key"] == "cup"
        and edge["alias_status"] == "alias"
        for edge in edges
    )


def test_test_set_exclusion_manifest_and_explicit_ids(tmp_path: Path) -> None:
    test_record = {
        "product_id": "ptest",
        "sku": "SKUT",
        "title": "测试集商品",
        "image_url": "/media/test.jpg",
        "garment_type": "bra",
        "dataset_type": "annotation",
        "labels": {"category": "文胸", "cup": "无钢圈"},
        "labeler": "alice",
        "reviewer": "bob",
        "status": "reviewed",
        "annotation_id": "atest",
        "reviewed_at": "2026-12-14T10:01:00+00:00",
        "image_sha256": "3" * 64,
        "split": "train",
    }
    train_record = _record(
        product_id="ptrain",
        annotation_id="atrain",
        image_url="/media/train.jpg",
        image_sha256="4" * 64,
        labels={"category": "女裤", "waist_type": "中腰"},
    )
    manifest_record = {
        "record_id": "rec-test-1",
        "product_id": "ptest",
        "sku": "SKUT",
        "annotation_id": "atest",
        "image_id": "image:ptest:main",
        "image_url": "/media/test.jpg",
        "image_sha256": "3" * 64,
        "registered_at": "2026-12-14T00:00:00+00:00",
        "manifest_version": "v1",
    }
    stats, nodes, edges, _ = _run(
        tmp_path,
        [test_record, train_record],
        manifest_records=[manifest_record],
    )
    assert stats["rows_accepted"] == 1
    assert stats["rows_rejected"] == 1
    assert stats["rejected_reasons"] == {"TEST_SET_MATCH": 1}
    assert stats["test_exclusion"]["matched_rows"] == 1
    manifest_file = tmp_path / "manifest-in.jsonl.json"
    # helper 使用的是 out 同目录的 manifest 文件名，改为按实际路径校验 hash。
    assert stats["manifest_sha256"] == hashlib.sha256(manifest_file.read_bytes()).hexdigest()
    assert not any("ptest" in node["id"] or "atest" in node["id"] for node in nodes)
    assert not any("ptest" in edge["from"] or "ptest" in edge["to"] for edge in edges)

    # 显式 image/product id 排除（不传 manifest）。
    stats2, nodes2, _, _ = _run(
        tmp_path,
        [_record(product_id="p1"), _record(product_id="p2", annotation_id="a2", image_url="/media/p2.jpg")],
        image_ids=["p2"],
        name="explicit.jsonl",
    )
    assert stats2["rows_accepted"] == 1
    assert stats2["rejected_reasons"] == {"TEST_SET_MATCH": 1}
    assert not any("p2" in node["id"] for node in nodes2)


def test_missing_exclusion_source_fails_closed(tmp_path: Path) -> None:
    input_path = tmp_path / "in.jsonl"
    _write_jsonl(input_path, [_record()])
    output_dir = tmp_path / "closed-out"
    with pytest.raises(kg.BuildError):
        kg.build_triples(input_path, output_dir)
    assert not output_dir.exists()
    assert kg.main([str(input_path), "--output-dir", str(output_dir)]) == 2
    assert not output_dir.exists()


def test_empty_input_and_idempotent_output(tmp_path: Path) -> None:
    stats, nodes, edges, out = _run(tmp_path, [], image_ids=[""], name="empty.jsonl")
    assert stats["rows_seen"] == 0
    assert stats["rows_accepted"] == 0
    assert stats["node_count"] == 0
    assert stats["edge_count"] == 0
    assert nodes == []
    assert edges == []
    assert (out / "nodes.jsonl").read_text(encoding="utf-8") == ""
    assert (out / "edges.jsonl").read_text(encoding="utf-8") == ""

    before = {
        name: (out / name).read_bytes()
        for name in ("nodes.jsonl", "edges.jsonl", "stats.json")
    }
    kg.build_triples(
        tmp_path / "empty.jsonl",
        out,
        exclude_manifests=[],
        exclude_image_id_groups=[[""]],
    )
    after = {
        name: (out / name).read_bytes()
        for name in ("nodes.jsonl", "edges.jsonl", "stats.json")
    }
    assert before == after


def test_relations_and_market_rules(tmp_path: Path) -> None:
    labels = {
        "category": "女裤",
        "waist_type": "中腰",
        "fit": "三角裤",
        "fabric": "蕾丝/网纱",
        "craft": "蕾丝拼接",
        "style": "休闲",
        "gusset": "纯棉裆",
        "selling_points": "透气",
    }
    stats, nodes, edges, _ = _run(
        tmp_path,
        [
            _record(
                product_id="pw",
                annotation_id="aw",
                image_url="/media/w.jpg",
                image_sha256="5" * 64,
                garment_type="women_panty",
                labels=labels,
                origin_country="CN",
                market_region="ID",
            )
        ],
        image_ids=[""],
    )
    by_type: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        by_type.setdefault(edge["type"], []).append(edge)
    by_id = _node_map(nodes)

    assert "category:women_panty" in by_id
    assert "attribute:gusset" in by_id
    assert len(by_type.get("CATEGORY_HAS_ATTRIBUTE", [])) == 7
    assert len(by_type.get("IMAGE_SHOWS_ATTRIBUTE_VALUE", [])) == 7
    assert len(by_type.get("ATTRIBUTE_VALUE_BELONGS_TO_ATTRIBUTE", [])) == 7

    craft_material = by_type["CRAFT_USES_MATERIAL"][0]
    assert craft_material["from"] == "craft:lace_splicing"
    assert craft_material["to"] == "material:lace_mesh"
    assert craft_material["source"] == "knowledge_base"
    assert craft_material["confidence"] == "interpreted"
    assert craft_material["knowledge_chunk_id"] == "KN-FAB-018"

    origin = by_type["PRODUCT_HAS_ORIGIN"][0]
    assert origin["to"] == "origin:CN"
    assert origin["provenance"]["source_column"] == "origin_country"
    market = by_type["PRODUCT_TARGETS_MARKET"][0]
    assert market["to"] == "market:tiktok:ID"
    assert market["provenance"]["source_column"] == "market_region"
    assert by_id["market:tiktok:ID"]["name"] == "TikTok Shop 印尼"
    assert by_type["MARKET_HAS_RULE"]
    for edge in by_type["MARKET_HAS_RULE"]:
        assert edge["from"] == "market:tiktok:ID"
        assert edge["platform"] == "tiktok"
        assert edge["source"] == "platform_rule"
        assert edge["source_url"]
        assert edge["last_verified"]
        rule = by_id[edge["to"]]
        assert "ID" in rule["regions_applicable"]
        assert rule["confidence"] in {"official", "interpreted", "pending", "reviewed", "unverified"}
    assert "rule:tiktok:TIKTOK-IMAGE-001" in by_id
    assert by_type["ANNOTATION_REFERENCES_IMAGE"][0]["provenance"]["annotation_id"] == "aw"
    assert stats["node_count"] == len(nodes)
    assert stats["edge_count"] == len(edges)


def test_global_market_skips_market_and_rule_edges(tmp_path: Path) -> None:
    _, nodes, edges, _ = _run(
        tmp_path,
        [_record(product_id="pg", annotation_id="ag", market_region="GLOBAL")],
        image_ids=[""],
        name="global.jsonl",
    )
    assert not any(node["type"] == "Market" for node in nodes)
    assert not any(edge["type"] in {"PRODUCT_TARGETS_MARKET", "MARKET_HAS_RULE"} for edge in edges)
    assert not any(node["type"] == "Rule" for node in nodes)


def test_default_strict_rejects_missing_evidence(tmp_path: Path) -> None:
    """缺任一证据字段都不得伪造；默认路径必须全部拒绝。"""
    for field in ("annotation_id", "reviewed_at", "image_sha256", "split"):
        row = _record(product_id=f"p-{field}", annotation_id=f"a-{field}")
        row.pop(field)
        stats, nodes, edges, _ = _run(
            tmp_path, [row], image_ids=[""], name=f"missing-{field}.jsonl"
        )
        assert stats["rows_accepted"] == 0, field
        assert stats["rejected_reasons"] == {"EVIDENCE_INCOMPLETE": 1}, field
        assert stats["evidence_fallbacks"]["annotation_id"] == 0
        assert stats["evidence_fallbacks"]["reviewed_at"] == 0
        assert stats["evidence_fallbacks"]["image_sha256"] == 0
        assert stats["evidence_fallbacks"]["split"] == 0
        assert nodes == [] and edges == []


def test_missing_reviewer_and_self_review_are_rejected(tmp_path: Path) -> None:
    missing_reviewer = _record(product_id="p-no-rev", annotation_id="a-no-rev", reviewer="")
    self_review = _record(product_id="p-self", annotation_id="a-self", reviewer="alice")
    stats1, nodes1, _, _ = _run(
        tmp_path, [missing_reviewer], image_ids=[""], name="no-reviewer.jsonl"
    )
    assert stats1["rows_accepted"] == 0
    assert stats1["rejected_reasons"] == {"SELF_REVIEW_OR_MISSING_REVIEWER": 1}
    assert nodes1 == []
    stats2, nodes2, _, _ = _run(
        tmp_path, [self_review], image_ids=[""], name="self-review.jsonl"
    )
    assert stats2["rows_accepted"] == 0
    assert stats2["rejected_reasons"] == {"SELF_REVIEW_OR_MISSING_REVIEWER": 1}
    assert nodes2 == []


def test_missing_image_sha_with_manifest_sha_is_fail_closed(tmp_path: Path) -> None:
    """manifest 按 SHA 排除时，输入缺真实 SHA 不能 accepted 后按“未命中”绕过。"""
    row = _record(product_id="ptest-no-sha", annotation_id="a-no-sha")
    row.pop("image_sha256")
    manifest = [{"record_id": "rec-sha", "image_sha256": "1" * 64}]
    stats, nodes, _, _ = _run(
        tmp_path, [row], manifest_records=manifest, name="sha-missing.jsonl"
    )
    assert stats["rows_accepted"] == 0
    assert stats["rows_rejected"] == 1
    assert stats["rejected_reasons"] == {"IMAGE_HASH_UNAVAILABLE": 1}
    assert stats["test_exclusion"]["matched_rows"] == 0
    assert nodes == []

    # 即使本地图片可读，输入字段缺失也必须 fail-closed，不能由脚本代补 SHA。
    local_image = tmp_path / "local.png"
    local_image.write_bytes(b"real-png-bytes")
    local_row = _record(product_id="ptest-local", annotation_id="a-local")
    local_row.pop("image_sha256")
    local_row["image_url"] = str(local_image)
    stats_local, nodes_local, _, _ = _run(
        tmp_path,
        [local_row],
        manifest_records=[{"record_id": "rec-local", "image_sha256": hashlib.sha256(b"real-png-bytes").hexdigest()}],
        name="sha-missing-local.jsonl",
    )
    assert stats_local["rows_accepted"] == 0
    assert stats_local["rejected_reasons"] == {"IMAGE_HASH_UNAVAILABLE": 1}
    assert stats_local["test_exclusion"]["matched_rows"] == 0
    assert nodes_local == []


def test_dataset_type_must_be_annotation(tmp_path: Path) -> None:
    wrong = _record(product_id="pw-workflow", annotation_id="aw-workflow", dataset_type="workflow")
    missing = _record(product_id="pw-missing", annotation_id="aw-missing")
    missing.pop("dataset_type")
    stats, nodes, _, _ = _run(
        tmp_path, [wrong, missing], image_ids=[""], name="dataset-type.jsonl"
    )
    assert stats["rows_accepted"] == 0
    assert stats["rejected_reasons"] == {"DATASET_TYPE_NOT_ANNOTATION": 2}
    assert nodes == []


def test_default_extractor_version_is_synced(tmp_path: Path) -> None:
    stats, nodes, edges, _ = _run(
        tmp_path, [_record(product_id="pv", annotation_id="av")], image_ids=[""], name="version.jsonl"
    )
    assert stats["extractor_version"] == "kg-triples-1.0"
    by_id = _node_map(nodes)
    assert by_id["annotation:av"]["provenance"]["extractor_version"] == "kg-triples-1.0"
    versioned_edges = [edge for edge in edges if "provenance" in edge]
    assert versioned_edges
    assert all(
        edge["provenance"]["extractor_version"] == "kg-triples-1.0" for edge in versioned_edges
    )


def test_conflicting_labels_rejected(tmp_path: Path) -> None:
    first = _record(product_id="pc", annotation_id="ac1", image_sha256="6" * 64)
    second = _record(
        product_id="pc",
        annotation_id="ac2",
        image_sha256="6" * 64,
        labels={"category": "文胸", "cup": "全罩杯"},
    )
    stats, nodes, _, _ = _run(tmp_path, [first, second], image_ids=[""])
    assert stats["rows_accepted"] == 1
    assert stats["rejected_reasons"] == {"CONFLICTING_LABELS": 1}
    assert not any(node["id"] == "annotation:ac2" for node in nodes)


def test_optional_annotation_fields_are_ignored_without_unknown_warning(tmp_path: Path) -> None:
    """标注导出的材质/洗护/尺码是选填扩展，不应让 KG 构建报 unknown_fields。"""
    labels = _record()["labels"] | {
        "material_composition": "锦纶82%/氨纶18%",
        "care_instructions": "手洗、不可漂白、阴凉处晾干",
        "size_range": "S-XL",
    }
    stats, nodes, _, _ = _run(
        tmp_path, [_record(labels=labels, annotation_id="aopt")], image_ids=[""]
    )
    assert stats["rows_accepted"] == 1
    assert stats["unknown_fields"] == []
    assert any(node["id"] == "annotation:aopt" for node in nodes)
