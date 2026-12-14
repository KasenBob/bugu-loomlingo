"""自动 OCR/视觉分析（t94）测试。

覆盖：Qwen 结构化结果解析、同图缓存、无 Key 502 且不写库、owner/admin 权限、
识别后 best-effort 自动触发。
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from app import routes as routes_module
from app.auth import create_access_token, hash_password
from app.config import get_settings
from app.db import SessionLocal
from app.models import Product, User
from app.services import auto_evidence

PAYLOAD = {
    "ocr_text": "UTO  Made in China  82% Nylon 18% Spandex  Size M  SAMPLE",
    "confidence": 0.92,
    "visual_analysis": {
        "logo": True,
        "brand_logo_text": "UTO",
        "watermark": True,
        "watermark_text": "SAMPLE",
        "exposed_skin": True,
        "transparent": False,
        "composition_text": "82% Nylon 18% Spandex",
        "origin_text": "Made in China",
        "certification_marks": [],
        "background": "white",
        "product_coverage_percent": 85,
        "front_view_in_entirety": True,
        "not_cropped": True,
        "color_image": True,
        "high_quality": True,
        "different_angles": True,
    },
}


class _Response:
    def raise_for_status(self):
        return None

    def json(self):
        return {
            "choices": [
                {"message": {"content": json.dumps(PAYLOAD, ensure_ascii=False)}}
            ]
        }


def _make_product(client, auth) -> tuple[str, Path]:
    response = client.post(
        "/api/v1/products",
        json={
            "sku": f"AI-{uuid4().hex[:8]}",
            "title": "自动视觉测试款",
            "garment_type": "men_panty",
            "market_region": "US",
        },
        headers=auth["admin"],
    )
    assert response.status_code == 201, response.text
    product_id = response.json()["id"]
    path = Path(get_settings().storage_dir) / f"auto-{uuid4().hex}.png"
    path.write_bytes(b"fake-image-bytes")
    with SessionLocal() as db:
        product = db.get(Product, product_id)
        product.image_url = f"/media/{path.name}"
        db.commit()
    return product_id, path


def test_auto_evidence_returns_structured_ocr_and_visual(monkeypatch, client, auth) -> None:
    """Qwen 返回的 OCR/logo/水印/暴露/成分/原产地全部落库并带证据图。"""
    monkeypatch.setattr(get_settings(), "dashscope_api_key", "test-key")
    monkeypatch.setattr(auto_evidence, "_image_to_data_url", lambda _: "data:image/jpeg;base64,AA")
    calls = []

    def fake_post(*args, **kwargs):
        calls.append(kwargs)
        return _Response()

    monkeypatch.setattr(auto_evidence.httpx, "post", fake_post)
    product_id, _ = _make_product(client, auth)

    response = client.post(
        f"/api/v1/products/{product_id}/auto-evidence",
        headers=auth["admin"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "ai"
    assert body["confidence"] == 0.92
    assert body["usable"] is True
    assert "Made in China" in body["ocr_text"]
    assert body["visual_analysis"]["logo"] is True
    assert body["visual_analysis"]["watermark"] is True
    assert body["visual_analysis"]["exposed_skin"] is True
    assert body["visual_analysis"]["origin_text"] == "Made in China"
    assert body["visual_analysis"]["composition_text"] == "82% Nylon 18% Spandex"
    assert body["evidence"][0]["image_url"].startswith("/media/")
    assert body["analyzed_at"]

    with SessionLocal() as db:
        product = db.get(Product, product_id)
        assert product is not None
        assert product.ocr_text and "Made in China" in product.ocr_text
        assert product.visual_analysis["source"] == "ai"
        assert product.visual_analysis["cache_key"]
    assert len(calls) == 1


def test_auto_evidence_cache_avoids_second_qwen_call(monkeypatch, client, auth) -> None:
    """同一 image_url + mtime 第二次直接命中缓存，不再调用模型。"""
    monkeypatch.setattr(get_settings(), "dashscope_api_key", "test-key")
    monkeypatch.setattr(auto_evidence, "_image_to_data_url", lambda _: "data:image/jpeg;base64,AA")
    calls = []

    def fake_post(*args, **kwargs):
        calls.append(kwargs)
        return _Response()

    monkeypatch.setattr(auto_evidence.httpx, "post", fake_post)
    product_id, _ = _make_product(client, auth)

    first = client.post(
        f"/api/v1/products/{product_id}/auto-evidence", headers=auth["admin"]
    )
    second = client.post(
        f"/api/v1/products/{product_id}/auto-evidence", headers=auth["admin"]
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["cached"] is False
    assert second.json()["cached"] is True
    assert len(calls) == 1


def test_auto_evidence_without_key_returns_502_and_does_not_write(
    monkeypatch, client, auth
) -> None:
    """无 Key 必须 502 明确失败，且不能写空/伪造的 visual_analysis。"""
    monkeypatch.setattr(get_settings(), "dashscope_api_key", "")
    product_id, _ = _make_product(client, auth)

    response = client.post(
        f"/api/v1/products/{product_id}/auto-evidence", headers=auth["admin"]
    )
    assert response.status_code == 502
    assert "DASHSCOPE_API_KEY" in response.json()["detail"]
    with SessionLocal() as db:
        product = db.get(Product, product_id)
        assert product is not None
        assert product.visual_analysis is None
        assert product.ocr_text is None


def test_auto_evidence_owner_and_admin_permissions(monkeypatch, client, auth) -> None:
    """owner 与 admin 可用，非 owner 普通卖家 403。"""
    monkeypatch.setattr(get_settings(), "dashscope_api_key", "test-key")
    monkeypatch.setattr(auto_evidence, "_image_to_data_url", lambda _: "data:image/jpeg;base64,AA")
    monkeypatch.setattr(auto_evidence.httpx, "post", lambda *a, **k: _Response())
    product_id, _ = _make_product(client, auth)

    with SessionLocal() as db:
        owner = User(
            id=str(uuid4()),
            username=f"owner-{uuid4().hex[:6]}",
            display_name="owner",
            password_hash=hash_password("secret"),
            role="user",
            is_active=True,
        )
        other = User(
            id=str(uuid4()),
            username=f"other-{uuid4().hex[:6]}",
            display_name="other",
            password_hash=hash_password("secret"),
            role="user",
            is_active=True,
        )
        db.add_all([owner, other])
        db.flush()
        product = db.get(Product, product_id)
        product.owner_id = owner.id
        db.commit()
        owner_token = create_access_token(owner)
        other_token = create_access_token(other)

    owner_resp = client.post(
        f"/api/v1/products/{product_id}/auto-evidence",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert owner_resp.status_code == 200
    other_resp = client.post(
        f"/api/v1/products/{product_id}/auto-evidence",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert other_resp.status_code == 403
    admin_resp = client.post(
        f"/api/v1/products/{product_id}/auto-evidence", headers=auth["admin"]
    )
    assert admin_resp.status_code == 200


def test_recognize_triggers_auto_evidence_in_background(monkeypatch, client, auth) -> None:
    """识别成功后只排队后台任务，不等自动视觉返回。"""
    product_id, _ = _make_product(client, auth)
    monkeypatch.setattr(
        routes_module,
        "recognize",
        lambda image_url, garment_type: {
            "items": {"category": {"value": "男裤", "confidence": 1.0}}
        },
    )
    called = []
    monkeypatch.setattr(
        routes_module,
        "run_auto_evidence_for_product",
        lambda pid: called.append(pid),
    )

    response = client.post(
        f"/api/v1/products/{product_id}/recognize", headers=auth["admin"]
    )
    assert response.status_code == 200, response.text
    assert called == [product_id]


def test_platform_uses_high_confidence_auto_evidence(monkeypatch) -> None:
    """高置信自动 logo/水印会进入平台规则，而不是被当成空字段。"""
    from app.models import Generation

    product = Product(
        id="p-auto",
        sku="AUTO-1",
        title="测试款",
        garment_type="women_panty",
        image_url="/media/main.png",
        market_region="TH",
        attributes={"items": {"fabric": {"value": "Nylon 82% / Spandex 18%"}}},
        visual_analysis={
            "source": "ai",
            "confidence": 0.92,
            "logo": True,
            "watermark": True,
            "background": "white",
            "product_coverage_percent": 80,
            "front_view_in_entirety": True,
            "not_cropped": True,
            "color_image": True,
            "high_quality": True,
            "different_angles": True,
            "no_duplicate_same_angle": True,
            "model": "qwen3-vl-plus",
        },
        ocr_text="UTO Made in China",
    )
    from app.models import ProductImage

    product.images = [
        ProductImage(
            id="img-auto",
            product_id=product.id,
            image_url="/media/main.png",
            filename="main.png",
            kind="upload",
            source="upload",
            sort_order=0,
            width_px=800,
            height_px=800,
        )
    ]
    generation = Generation(
        id="g-auto",
        product_id=product.id,
        platform="tiktok",
        language="en",
        variant="stable",
        market_region="TH",
        content={
            "title": "Men's Boxer Briefs",
            "description": "Soft cotton underwear.",
            "bullets": ["Soft cotton"],
        },
    )
    generation.product = product

    from app.services import compliance_llm

    monkeypatch.setattr(
        compliance_llm,
        "_call_llm",
        lambda generation: {
            "checks": [
                {
                    "rule_id": spec["rule_id"],
                    "level": "pass",
                    "message": "ok",
                    "suggestion": "keep",
                }
                for spec in compliance_llm.RULE_SPECS
            ]
        },
    )
    result = compliance_llm.assess_compliance(generation)
    checks = {item["rule_id"]: item for item in result["platform_checks"]}
    assert checks["TIKTOK-IP-001"]["level"] == "high"
    assert checks["TIKTOK-IMAGE-005"]["level"] in {"pass", "warn", "high"}


def test_auto_evidence_preserves_manual_ocr(monkeypatch, client, auth) -> None:
    """已有手工 OCR 时自动结果只写 visual_analysis，不覆盖手工文本。"""
    monkeypatch.setattr(get_settings(), "dashscope_api_key", "test-key")
    monkeypatch.setattr(auto_evidence, "_image_to_data_url", lambda _: "data:image/jpeg;base64,AA")
    monkeypatch.setattr(auto_evidence.httpx, "post", lambda *a, **k: _Response())
    product_id, _ = _make_product(client, auth)
    with SessionLocal() as db:
        product = db.get(Product, product_id)
        product.ocr_text = "人工 OCR：MADE IN CHINA"
        db.commit()

    response = client.post(
        f"/api/v1/products/{product_id}/auto-evidence", headers=auth["admin"]
    )
    assert response.status_code == 200
    body = response.json()
    assert body["manual_overridden"] is True
    assert body["ocr_text"] == "人工 OCR：MADE IN CHINA"
    assert body["auto_ocr_text"].startswith("UTO")
    with SessionLocal() as db:
        product = db.get(Product, product_id)
        assert product.ocr_text == "人工 OCR：MADE IN CHINA"


def test_low_confidence_auto_evidence_is_not_used_by_platform(monkeypatch) -> None:
    """低置信自动 logo 不能触发 IP high；平台保持 skipped/manual 而不是伪造结果。"""
    from app.models import Generation, ProductImage
    from app.services import compliance_llm

    product = Product(
        id="p-low",
        sku="LOW-1",
        title="测试款",
        garment_type="women_panty",
        image_url="/media/main.png",
        market_region="TH",
        attributes={"items": {"fabric": {"value": "Nylon 82% / Spandex 18%"}}},
        visual_analysis={
            "source": "ai",
            "confidence": 0.3,
            "logo": True,
            "model": "qwen3-vl-plus",
        },
        ocr_text="UTO Made in China",
    )
    product.images = [
        ProductImage(
            id="img-low",
            product_id=product.id,
            image_url="/media/main.png",
            filename="main.png",
            kind="upload",
            source="upload",
            sort_order=0,
            width_px=800,
            height_px=800,
        )
    ]
    generation = Generation(
        id="g-low",
        product_id=product.id,
        platform="tiktok",
        language="en",
        variant="stable",
        market_region="TH",
        content={
            "title": "Men's Boxer Briefs",
            "description": "Soft cotton underwear.",
            "bullets": ["Soft cotton"],
        },
    )
    generation.product = product
    monkeypatch.setattr(
        compliance_llm,
        "_call_llm",
        lambda generation: {
            "checks": [
                {
                    "rule_id": spec["rule_id"],
                    "level": "pass",
                    "message": "ok",
                    "suggestion": "keep",
                }
                for spec in compliance_llm.RULE_SPECS
            ]
        },
    )
    result = compliance_llm.assess_compliance(generation)
    checks = {item["rule_id"]: item for item in result["platform_checks"]}
    ip = checks.get("TIKTOK-IP-001")
    assert ip is None or ip["level"] != "high"
    assert "自动视觉识别到品牌" not in (ip or {}).get("message", "")
    # 低置信自动结果走 skipped/details，而不是把 image.visual_analysis 当成可用。
    assert "TIKTOK-IP-001" not in checks or ip["level"] == "skipped"
