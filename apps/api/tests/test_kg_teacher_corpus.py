"""t133：从 reviewed 标注生成多风格教师语料（实体/关系确定性映射）。"""
from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.auth import create_access_token, hash_password
from app.db import SessionLocal
from app.models import Annotation, KGTextSample, Product, User
from app.services import kg_teacher, kg_text, llm
from app.services.kg_text import split_for_product, training_contract

BRA_LABELS = {
    "category": "文胸",
    "cup": "3/4 杯",
    "strap": "固定",
    "lace": "蕾丝",
    "fabric": "锦纶/氨纶",
    "craft": "无钢圈",
    "style": "通勤",
    "selling_points": "透气、舒适",
}


def _product(garment_type: str = "bra") -> Product:
    with SessionLocal() as db:
        product = Product(
            id=str(uuid4()),
            sku=f"KGT-{uuid4().hex[:10]}",
            title="教师语料测试商品",
            image_url="/media/test.jpg",
            garment_type=garment_type,
            status="confirmed",
            attributes={},
            dataset_type="workflow",
        )
        db.add(product)
        db.commit()
        db.refresh(product)
        return product


def _annotation(
    product: Product,
    users: dict,
    *,
    labels: dict | None = None,
    status: str = "reviewed",
) -> str:
    with SessionLocal() as db:
        annotation = Annotation(
            id=str(uuid4()),
            product_id=product.id,
            labels=BRA_LABELS if labels is None else labels,
            status=status,
            labeler=users["labeler"]["display_name"],
            labeler_id=users["labeler"]["id"],
            reviewer=users["reviewer"]["display_name"] if status == "reviewed" else None,
            reviewer_id=users["reviewer"]["id"] if status == "reviewed" else None,
            reviewed_at=datetime.now(UTC) if status == "reviewed" else None,
        )
        db.add(annotation)
        db.commit()
        return annotation.id


def _fake_text(facts: list[dict[str, str]]) -> str:
    parts = [f"{item['label']}为{item['value']}" for item in facts]
    return "本款" + "，".join(parts) + "。整体做工细致，适合日常穿着，舒适好搭配。"


def _fake_teacher(monkeypatch, text_builder=_fake_text, fail_styles: set[str] | None = None):
    calls: list[str] = []

    def fake(style: str, facts: list[dict[str, str]], feedback: str | None = None):
        calls.append(style)
        if fail_styles and style in fail_styles:
            raise llm.CopyGenerationError("模拟教师模型失败")
        return text_builder(facts), "fake-teacher"

    monkeypatch.setattr(kg_teacher, "generate_teacher_text", fake)
    return calls


def _samples(annotation_id: str) -> list[KGTextSample]:
    with SessionLocal() as db:
        return (
            db.query(KGTextSample)
            .filter(KGTextSample.annotation_id == annotation_id)
            .all()
        )


def test_generate_three_styles_and_deterministic_mapping(client, auth, users, monkeypatch):
    product = _product()
    annotation_id = _annotation(product, users)
    calls = _fake_teacher(monkeypatch)

    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={},
        headers=auth["labeler"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created_count"] == 3
    assert len(body["created"]) == 3
    assert {item["style"] for item in body["created"]} == set(kg_teacher.STYLES)
    assert body["warnings"] == []
    assert body["failed"] == []
    assert set(calls) == set(kg_teacher.STYLES)
    assert all(item["source"] == "teacher_synthetic" for item in body["created"])
    assert all(item["annotation_id"] == annotation_id for item in body["created"])
    assert all(item["status"] == "draft" for item in body["created"])
    assert all(item["teacher_model"] == "fake-teacher" for item in body["created"])
    assert all(item["split"] == split_for_product(product.id) for item in body["created"])
    assert all(item["category"] == "bra" for item in body["created"])

    first = body["created"][0]
    assert len(first["entities"]) == 9  # 8 属性，卖点拆成 2 个
    assert [entity["type"] for entity in first["entities"]].count("Product") == 1
    assert all(entity["start"] < entity["end"] for entity in first["entities"])
    assert len(first["relations"]) == 8
    assert {rel["relation"] for rel in first["relations"]} == {
        "HAS_CUP",
        "HAS_STRAP",
        "HAS_TRIM",
        "HAS_FEATURE",
        "HAS_FABRIC",
        "HAS_CRAFT",
        "SUITABLE_FOR",
    }
    entities_by_id = {entity["id"]: entity for entity in first["entities"]}
    product_ids = {
        entity["id"] for entity in first["entities"] if entity["type"] == "Product"
    }
    strap = next(entity for entity in first["entities"] if entity["text"] == "固定")
    trim = next(entity for entity in first["entities"] if entity["text"] == "蕾丝")
    assert strap["type"] == "Strap"
    assert trim["type"] == "Trim"
    assert any(
        rel["relation"] == "HAS_STRAP"
        and rel["head"] in product_ids
        and entities_by_id[rel["tail"]]["type"] == "Strap"
        for rel in first["relations"]
    )
    assert any(
        rel["relation"] == "HAS_TRIM"
        and rel["head"] in product_ids
        and entities_by_id[rel["tail"]]["type"] == "Trim"
        for rel in first["relations"]
    )

    # 按 annotation / source / style 过滤列表
    listed = client.get(
        "/api/v1/kg-text-samples",
        params={
            "annotation_id": annotation_id,
            "source": "teacher_synthetic",
            "style": "listing_short",
            "status": "all",
        },
        headers=auth["labeler"],
    )
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1
    assert listed.json()["items"][0]["style"] == "listing_short"


MEN_PANTY_LABELS = {
    "category": "男裤",
    "waist_type": "中腰",
    "fit": "平角裤",
    "fabric": "棉/氨纶",
    "craft": "U凸立体",
    "style": "休闲",
    "gusset": "囊袋",
    "selling_points": "透气、不勒",
}


def test_generate_panty_corpus_uses_garment_entity_contract(client, auth, users, monkeypatch):
    """回归：裤类教师生成必须按裤类 ontology 校验，不能退回 bra 默认。

    之前 generate_for_style 未传 garment_type，导致 Fit/Gusset/HAS_FIT 被判为
    “不适用于 bra”，所有裤类教师生成 502。
    """
    product = _product("men_panty")
    annotation_id = _annotation(product, users, labels=MEN_PANTY_LABELS)
    _fake_teacher(monkeypatch)

    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={"styles": ["listing_short"]},
        headers=auth["labeler"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created_count"] == 1
    sample = body["created"][0]
    assert sample["category"] == "men_panty"
    entity_types = {entity["type"] for entity in sample["entities"]}
    assert {"Product", "Fit", "Fabric", "Craft", "Gusset", "Scenario", "Feature"} <= entity_types
    assert {rel["relation"] for rel in sample["relations"]} == {
        "HAS_FIT",
        "HAS_FABRIC",
        "HAS_CRAFT",
        "HAS_GUSSET",
        "SUITABLE_FOR",
        "HAS_FEATURE",
    }
    validate = kg_text.validate_for_submit(
        text=sample["text"],
        entities=sample["entities"],
        relations=sample["relations"],
        negative=False,
        note=None,
        garment_type="men_panty",
    )
    assert validate == []


def test_only_reviewed_and_permissions(client, auth, users, monkeypatch):
    product = _product()
    draft_annotation = _annotation(product, users, status="draft")
    calls = _fake_teacher(monkeypatch)
    response = client.post(
        f"/api/v1/annotations/{draft_annotation}/generate-corpus",
        json={},
        headers=auth["labeler"],
    )
    assert response.status_code == 422
    assert calls == []

    annotation_id = _annotation(_product(), users)
    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={},
        headers=auth["reviewer"],
    )
    assert response.status_code == 403
    assert calls == []

    with SessionLocal() as db:
        normal = User(
            id=str(uuid4()),
            username=f"user-{uuid4().hex[:8]}",
            display_name="普通用户",
            password_hash=hash_password("secret123"),
            role="user",
            is_active=True,
        )
        db.add(normal)
        db.commit()
        token = create_access_token(normal)
    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403

    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={"styles": ["detail_long"]},
        headers=auth["admin"],
    )
    assert response.status_code == 200
    assert response.json()["created_count"] == 1


def test_missing_facts_rejected_422(client, auth, users, monkeypatch):
    product = _product()
    annotation_id = _annotation(product, users, labels={"category": "文胸"})
    calls = _fake_teacher(monkeypatch)
    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={},
        headers=auth["labeler"],
    )
    assert response.status_code == 422
    assert "缺少必需属性" in response.json()["detail"]
    assert calls == []
    assert _samples(annotation_id) == []


def test_text_missing_fact_retries_and_partial_failure(client, auth, users, monkeypatch):
    product = _product()
    annotation_id = _annotation(product, users)

    _fake_teacher(monkeypatch, fail_styles={"detail_long"})
    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={"styles": ["listing_short", "detail_long"]},
        headers=auth["labeler"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["created_count"] == 1
    assert len(body["failed"]) == 1
    assert body["failed"][0]["style"] == "detail_long"
    assert any("模拟教师模型失败" in warning for warning in body["warnings"])
    assert {row.style for row in _samples(annotation_id)} == {"listing_short"}


def test_text_missing_fact_retried_then_rejected(client, auth, users, monkeypatch):
    product = _product()
    annotation_id = _annotation(product, users)

    def missing_cup(facts):
        return "本款文胸为女款日常款式，做工细致，适合日常穿着，整体舒适好搭配，尺码标准。"

    calls = _fake_teacher(monkeypatch, text_builder=missing_cup)
    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={"styles": ["listing_short"]},
        headers=auth["labeler"],
    )
    assert response.status_code == 502
    assert "生成失败" in response.json()["detail"]
    # 缺必需事实会带着反馈重试一次
    assert calls == ["listing_short", "listing_short"]
    assert _samples(annotation_id) == []


def test_all_llm_failure_502_and_no_rows(client, auth, users, monkeypatch):
    product = _product()

    def boom(*args, **kwargs):
        raise llm.CopyGenerationError("模拟教师模型不可用")

    monkeypatch.setattr(kg_teacher, "generate_teacher_text", boom)
    annotation_id = _annotation(product, users)
    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={"styles": ["listing_short", "detail_long", "buyer_colloquial"]},
        headers=auth["labeler"],
    )
    assert response.status_code == 502
    assert "生成失败" in response.json()["detail"]
    assert _samples(annotation_id) == []


def test_duplicate_skip_and_force_overwrite(client, auth, users, monkeypatch):
    product = _product()
    annotation_id = _annotation(product, users)
    calls = _fake_teacher(monkeypatch)
    first = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={},
        headers=auth["labeler"],
    ).json()
    assert first["created_count"] == 3
    ids = {item["style"]: item["id"] for item in first["created"]}
    call_count = len(calls)

    # force=false 幂等：不调用模型、不覆盖
    again = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={},
        headers=auth["labeler"],
    )
    assert again.status_code == 200
    assert again.json()["created_count"] == 0
    assert len(again.json()["warnings"]) == 3
    assert len(calls) == call_count
    assert len(_samples(annotation_id)) == 3

    # force=true 覆盖同一 (annotation_id, style) 行，id 不变，状态重置为 draft
    calls.clear()
    force = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={"styles": ["listing_short"], "force": True},
        headers=auth["labeler"],
    )
    assert force.status_code == 200
    overwritten = force.json()["created"][0]
    assert overwritten["id"] == ids["listing_short"]
    assert overwritten["status"] == "draft"
    assert len(_samples(annotation_id)) == 3
    assert len(calls) == 1


def test_fact_matching_tolerates_space_omission(client, auth, users, monkeypatch):
    """真实教师模型常把“3/4 杯”写成“3/4杯”，不能因此判定缺事实。"""
    product = _product()
    annotation_id = _annotation(product, users)

    def compact_spaces(facts):
        parts = [
            f"{item['label']}为{item['value'].replace(' ', '')}" for item in facts
        ]
        return "本款" + "，".join(parts) + "。整体做工细致，适合日常穿着，舒适好搭配。"

    _fake_teacher(monkeypatch, text_builder=compact_spaces)
    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={"styles": ["listing_short"]},
        headers=auth["labeler"],
    )
    assert response.status_code == 200, response.text
    created = response.json()["created"][0]
    cup = next(entity for entity in created["entities"] if entity["type"] == "Cup")
    assert cup["text"] == "3/4杯"
    assert created["text"][cup["start"] : cup["end"]] == "3/4杯"
    assert all(
        entity["text"] == created["text"][entity["start"] : entity["end"]]
        for entity in created["entities"]
    )


def test_training_contract_declares_strap_and_trim(monkeypatch):
    """ontology 与内置 fallback 都必须支持 Strap/Trim 及对应关系。"""
    for use_fallback in (False, True):
        if use_fallback:
            monkeypatch.setattr(kg_text, "_ontology_path", lambda: None)
        else:
            assert kg_text._ontology_path() == (
                Path(__file__).resolve().parents[1] / "app" / "data" / "kg" / "ontology.json"
            )
        kg_text.training_contract.cache_clear()
        try:
            entities, relations, endpoints = training_contract()
            assert {"Strap", "Trim"} <= entities
            assert {"HAS_STRAP", "HAS_TRIM"} <= relations
            assert endpoints["HAS_STRAP"][1] == "Strap"
            assert endpoints["HAS_TRIM"][1] == "Trim"
        finally:
            kg_text.training_contract.cache_clear()


def test_duplicate_styles_422(client, auth, users, monkeypatch):
    product = _product()
    annotation_id = _annotation(product, users)
    calls = _fake_teacher(monkeypatch)
    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={"styles": ["listing_short", "listing_short"]},
        headers=auth["labeler"],
    )
    assert response.status_code == 422
    assert calls == []


def test_export_includes_teacher_fields(client, auth, users, monkeypatch):
    product = _product()
    annotation_id = _annotation(product, users)
    _fake_teacher(monkeypatch)
    response = client.post(
        f"/api/v1/annotations/{annotation_id}/generate-corpus",
        json={},
        headers=auth["labeler"],
    )
    assert response.status_code == 200
    samples = response.json()["created"]
    for sample in samples:
        submitted = client.post(
            f"/api/v1/kg-text-samples/{sample['id']}/submit",
            headers=auth["labeler"],
        )
        assert submitted.status_code == 200, submitted.text
        reviewed = client.post(
            f"/api/v1/kg-text-samples/{sample['id']}/review",
            json={"decision": "approved", "note": "教师语料结构正确"},
            headers=auth["reviewer"],
        )
        assert reviewed.status_code == 200, reviewed.text

    exported = client.post("/api/v1/kg-text-samples/export", headers=auth["admin"])
    assert exported.status_code == 200, exported.text
    export_path = Path(exported.json()["path"])
    try:
        lines: list[dict] = []
        for split_path in export_path.glob("**/*.jsonl"):
            lines.extend(
                json.loads(line)
                for line in split_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        assert len(lines) == 3
        assert all(item["source"] == "teacher_synthetic" for item in lines)
        assert all(item["annotation_id"] == annotation_id for item in lines)
        assert all(item["style"] in kg_teacher.STYLES for item in lines)
        assert all(item["teacher_model"] == "fake-teacher" for item in lines)
    finally:
        shutil.rmtree(export_path, ignore_errors=True)
