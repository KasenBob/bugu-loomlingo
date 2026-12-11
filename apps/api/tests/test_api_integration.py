"""DB-backed integration tests for authentication, permissions and transactions.

Run with a local PostgreSQL (see tests/conftest.py). These tests intentionally
exercise the HTTP layer so that dependency wiring and status codes are covered,
not just the service functions.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image

from app.config import get_settings
from app.db import SessionLocal
from app.models import Annotation, Generation, Product, ProductImage


def _png(size: tuple[int, int] = (8, 8), color: str = "white") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _labels(**overrides: str) -> dict[str, str]:
    labels = {
        "category": "文胸",
        "cup": "无钢圈",
        "strap": "固定",
        "lace": "光面",
        "fabric": "锦纶/氨纶",
        "craft": "果冻条",
        "style": "通勤",
        "selling_points": "舒适",
    }
    labels.update(overrides)
    return labels


def _create_product(client, sku: str | None = None) -> dict:
    response = client.post(
        "/api/v1/products",
        json={"sku": sku or f"T-{uuid4().hex[:8]}", "title": "测试样衣"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _seed_generation(sku: str | None = None, compliance_score: int | None = None) -> tuple[str, str]:
    with SessionLocal() as db:
        product = Product(
            id=str(uuid4()),
            sku=sku or f"SEED-{uuid4().hex[:8]}",
            title="图片集测试样衣",
            attributes={},
            status="recognized",
        )
        generation = Generation(
            id=str(uuid4()),
            product_id=product.id,
            platform="tiktok",
            language="en",
            variant="stable",
            content={"title": "Seamless Bra"},
            compliance_score=compliance_score,
            content_confirmed_at=(
                datetime.now(UTC) if compliance_score == 100 else None
            ),
        )
        db.add_all([product, generation])
        db.commit()
        return product.id, generation.id


def _passing_compliance(generation: Generation) -> dict:
    return {
        "generation_id": generation.id,
        "score": 100,
        "export_allowed": True,
        "counts": {"pass": 1, "warn": 0, "high": 0},
        "checks": [],
        "rules_version": "test",
        "checked_at": datetime.now(UTC),
    }


# --------------------------------------------------------------------------- auth


def test_login_rejects_bad_credentials_and_inactive_users(client, auth, users) -> None:
    wrong = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "wrong"}
    )
    assert wrong.status_code == 401

    disabled = client.patch(
        f"/api/v1/users/{users['labeler2']['id']}",
        json={"is_active": False},
        headers=auth["admin"],
    )
    assert disabled.status_code == 200
    login = client.post(
        "/api/v1/auth/login", json={"username": "labeler2", "password": "secret123"}
    )
    assert login.status_code == 403

    demote_self = client.patch(
        f"/api/v1/users/{users['admin']['id']}",
        json={"role": "labeler"},
        headers=auth["admin"],
    )
    assert demote_self.status_code == 400


def test_login_sets_cookie_and_me_accepts_bearer_or_cookie(client, users) -> None:
    response = client.post(
        "/api/v1/auth/login", json={"username": "labeler", "password": "secret123"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["username"] == "labeler"
    token = body["access_token"]
    assert "bugu_session" in response.cookies

    bearer = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert bearer.status_code == 200
    assert bearer.json()["role"] == "labeler"

    client.cookies.clear()
    anonymous = client.get("/api/v1/auth/me")
    assert anonymous.status_code == 401

    cookie = client.get("/api/v1/auth/me", cookies={"bugu_session": token})
    assert cookie.status_code == 200

    assert client.post("/api/v1/auth/logout").status_code == 200


def test_only_admin_can_manage_users(client, auth, users) -> None:
    assert client.get("/api/v1/users").status_code == 401
    assert (
        client.get("/api/v1/users", headers=auth["labeler"]).status_code == 403
    )

    listed = client.get("/api/v1/users", headers=auth["admin"])
    assert listed.status_code == 200
    assert {item["username"] for item in listed.json()} >= {
        "admin",
        "labeler",
        "reviewer",
    }

    duplicate = client.post(
        "/api/v1/users",
        json={
            "username": "labeler",
            "display_name": "重复",
            "password": "secret123",
            "role": "labeler",
        },
        headers=auth["admin"],
    )
    assert duplicate.status_code == 409

    missing = client.patch(
        "/api/v1/users/does-not-exist",
        json={"display_name": "x"},
        headers=auth["admin"],
    )
    assert missing.status_code == 404


# ------------------------------------------------------------------------ products


def test_duplicate_sku_returns_409_instead_of_500(client) -> None:
    sku = f"DUP-{uuid4().hex[:8]}"
    first = _create_product(client, sku=sku)
    assert first["sku"] == sku

    duplicate = client.post(
        "/api/v1/products", json={"sku": sku, "title": "重复 SKU"}
    )
    assert duplicate.status_code == 409
    assert "SKU" in duplicate.json()["detail"]
    assert len(client.get("/api/v1/products", params={"limit": 50}).json()) == 1


def test_delete_product_requires_admin_and_cleans_children(client, auth) -> None:
    product = _create_product(client)
    product_id = product["id"]

    uploaded = client.post(
        f"/api/v1/products/{product_id}/images",
        files={"file": ("main.png", _png(), "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    image_url = uploaded.json()["image_url"]
    media_path = Path(get_settings().storage_dir) / image_url.removeprefix("/media/")
    assert media_path.exists()

    assert client.delete(f"/api/v1/products/{product_id}").status_code == 401
    assert (
        client.delete(
            f"/api/v1/products/{product_id}", headers=auth["labeler"]
        ).status_code
        == 403
    )

    deleted = client.delete(
        f"/api/v1/products/{product_id}", headers=auth["admin"]
    )
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/products/{product_id}").status_code == 404
    assert not media_path.exists()
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=product_id).count() == 0


# ------------------------------------------------------------------------- uploads


def test_upload_validates_extension_content_and_size(client) -> None:
    wrong_extension = client.post(
        "/api/v1/uploads", files={"file": ("a.gif", b"GIF89a", "image/gif")}
    )
    assert wrong_extension.status_code == 400

    fake_image = client.post(
        "/api/v1/uploads", files={"file": ("a.png", b"not-an-image", "image/png")}
    )
    assert fake_image.status_code == 400
    assert "有效图片" in fake_image.json()["detail"]

    valid = client.post(
        "/api/v1/uploads",
        files={"file": ("main.png", _png(), "image/png")},
    )
    assert valid.status_code == 200
    media = client.get(valid.json()["url"])
    assert media.status_code == 200

    too_large = client.post(
        "/api/v1/uploads",
        files={
            "file": (
                "big.png",
                b"x" * (10 * 1024 * 1024 + 1),
                "image/png",
            )
        },
    )
    assert too_large.status_code == 413


# --------------------------------------------------------------------- annotations


def test_annotation_cross_user_access_is_rejected(client, auth, users) -> None:
    product = _create_product(client)
    product_id = product["id"]

    saved = client.put(
        f"/api/v1/annotations/{product_id}",
        json={"labels": _labels(), "notes": "first"},
        headers=auth["labeler"],
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["labeler_id"] == users["labeler"]["id"]

    other_save = client.put(
        f"/api/v1/annotations/{product_id}",
        json={"labels": _labels()},
        headers=auth["labeler2"],
    )
    assert other_save.status_code == 403

    other_view = client.get(
        f"/api/v1/annotations/{product_id}", headers=auth["labeler2"]
    )
    assert other_view.status_code == 403

    owner_view = client.get(
        f"/api/v1/annotations/{product_id}", headers=auth["labeler"]
    )
    assert owner_view.status_code == 200

    # Reviewers cannot peek at drafts.
    draft_view = client.get(
        f"/api/v1/annotations/{product_id}", headers=auth["reviewer"]
    )
    assert draft_view.status_code == 403

    assert client.get("/api/v1/annotations/stats").status_code == 401


def test_submit_validation_does_not_persist_partial_annotation(client, auth) -> None:
    product = _create_product(client)
    product_id = product["id"]

    response = client.post(
        f"/api/v1/annotations/{product_id}/submit",
        json={"labels": {"category": "文胸"}},
        headers=auth["labeler"],
    )
    assert response.status_code == 422
    with SessionLocal() as db:
        assert db.query(Annotation).filter_by(product_id=product_id).count() == 0
        assert db.get(Product, product_id).status == "draft"


def test_submit_review_reject_resubmit_and_export(client, auth, users) -> None:
    product = _create_product(client)
    product_id = product["id"]

    assert (
        client.put(
            f"/api/v1/annotations/{product_id}",
            json={"labels": _labels()},
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    submitted = client.post(
        f"/api/v1/annotations/{product_id}/submit",
        json={"labels": _labels(), "notes": "done"},
        headers=auth["labeler"],
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"

    duplicate = client.post(
        f"/api/v1/annotations/{product_id}/submit",
        json={"labels": _labels()},
        headers=auth["labeler"],
    )
    assert duplicate.status_code == 409

    # Export before review is empty, and labelers cannot export at all.
    assert (
        client.get("/api/v1/annotations/export", headers=auth["labeler"]).status_code
        == 403
    )
    early_export = client.get("/api/v1/annotations/export", headers=auth["reviewer"])
    assert early_export.status_code == 200
    assert early_export.headers["X-Annotation-Count"] == "0"

    # Rejecting requires a reason.
    no_note = client.post(
        f"/api/v1/annotations/{product_id}/review",
        json={"decision": "rejected"},
        headers=auth["reviewer"],
    )
    assert no_note.status_code == 422

    rejected = client.post(
        f"/api/v1/annotations/{product_id}/review",
        json={"decision": "rejected", "note": "肩带描述不准确"},
        headers=auth["reviewer"],
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["reviewer_id"] == users["reviewer"]["id"]

    # Editing a rejected row resets it to draft and clears the review.
    reset = client.put(
        f"/api/v1/annotations/{product_id}",
        json={"labels": _labels(), "notes": "已修正"},
        headers=auth["labeler"],
    )
    assert reset.status_code == 200
    assert reset.json()["status"] == "draft"
    assert reset.json()["reviewer_id"] is None

    assert (
        client.post(
            f"/api/v1/annotations/{product_id}/submit",
            json={"labels": _labels()},
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    approved = client.post(
        f"/api/v1/annotations/{product_id}/review",
        json={"decision": "reviewed", "note": "通过"},
        headers=auth["reviewer"],
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "reviewed"

    export = client.get("/api/v1/annotations/export", headers=auth["reviewer"])
    assert export.status_code == 200
    assert export.headers["X-Annotation-Count"] == "1"
    record = json.loads(export.text.strip())
    assert record["product_id"] == product_id
    assert record["reviewer"] == users["reviewer"]["display_name"]
    assert record["labels"]["category"] == "文胸"

    # A labeler cannot submit a review decision.
    assert (
        client.post(
            f"/api/v1/annotations/{product_id}/review",
            json={"decision": "reviewed"},
            headers=auth["labeler"],
        ).status_code
        == 403
    )


def test_reviewer_cannot_review_own_annotation(client, auth, users) -> None:
    product = _create_product(client)
    with SessionLocal() as db:
        db.add(
            Annotation(
                id=str(uuid4()),
                product_id=product["id"],
                labels=_labels(),
                status="submitted",
                labeler=users["reviewer"]["display_name"],
                labeler_id=users["reviewer"]["id"],
            )
        )
        db.commit()

    response = client.post(
        f"/api/v1/annotations/{product['id']}/review",
        json={"decision": "reviewed"},
        headers=auth["reviewer"],
    )
    assert response.status_code == 403
    assert "自己" in response.json()["detail"]


# ----------------------------------------------------------------------- image set


def test_image_set_failure_keeps_previous_set(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    product_id, _ = _seed_generation(compliance_score=100)
    png = _png(color="red")

    monkeypatch.setattr("app.routes.assess_compliance", _passing_compliance)
    monkeypatch.setattr(
        "app.routes.build_image_set",
        lambda _generation, _product: [("main", png), ("detail", png)],
    )
    created = client.post(f"/api/v1/products/{product_id}/image-set/generate")
    assert created.status_code == 200, created.text
    assert len(created.json()) == 2
    with SessionLocal() as db:
        rows = (
            db.query(ProductImage)
            .filter_by(product_id=product_id, source="generated")
            .all()
        )
        assert len(rows) == 2
        old_urls = [row.image_url for row in rows]

    def boom(_generation: Generation, _product: Product):
        raise RuntimeError("render failed")

    monkeypatch.setattr("app.routes.build_image_set", boom)
    failed = client.post(f"/api/v1/products/{product_id}/image-set/generate")
    assert failed.status_code == 500

    with SessionLocal() as db:
        rows = (
            db.query(ProductImage)
            .filter_by(product_id=product_id, source="generated")
            .all()
        )
        assert sorted(row.image_url for row in rows) == sorted(old_urls)
    for url in old_urls:
        assert (
            Path(get_settings().storage_dir) / url.removeprefix("/media/")
        ).exists(), "previous image files must survive a failed regeneration"


def test_submit_claims_legacy_annotation_without_labeler(client, auth, users) -> None:
    """Rows created before auth existed have labeler_id = NULL and must be claimable."""
    product = _create_product(client)
    with SessionLocal() as db:
        db.add(
            Annotation(
                id=str(uuid4()),
                product_id=product["id"],
                labels=_labels(),
                status="draft",
                labeler="旧数据",
                labeler_id=None,
            )
        )
        db.commit()

    response = client.post(
        f"/api/v1/annotations/{product['id']}/submit",
        json={"labels": _labels()},
        headers=auth["labeler2"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["labeler_id"] == users["labeler2"]["id"]
    assert body["status"] == "submitted"


def test_cannot_delete_an_image_through_another_product(client, auth) -> None:
    owner = _create_product(client)
    other = _create_product(client)
    uploaded = client.post(
        f"/api/v1/products/{owner['id']}/images",
        files={"file": ("main.png", _png(), "image/png")},
    )
    assert uploaded.status_code == 201
    image_id = uploaded.json()["id"]

    wrong = client.delete(f"/api/v1/products/{other['id']}/images/{image_id}")
    assert wrong.status_code == 404

    assert (
        len(client.get(f"/api/v1/products/{owner['id']}/images").json()) == 1
    )


def test_single_compliance_rule_rechecks_only_that_rule(client, monkeypatch):
    _, generation_id = _seed_generation()
    calls: list[str] = []

    def fake_single(_generation: Generation, rule_id: str) -> dict:
        calls.append(rule_id)
        return {
            "rule_id": rule_id,
            "category": "原产地/认证",
            "level": "pass",
            "message": "已标注原产地",
            "suggestion": "保持",
            "location": "description",
        }

    monkeypatch.setattr("app.routes.assess_single", fake_single)
    response = client.post(f"/api/v1/generations/{generation_id}/compliance/ORIGIN")
    assert response.status_code == 200, response.text
    assert response.json()["rule_id"] == "ORIGIN"
    assert calls == ["ORIGIN"]

    missing = client.post(f"/api/v1/generations/{generation_id}/compliance/UNKNOWN")
    assert missing.status_code == 404


# ------------------------------------------------------------------- workflow


def _workflow_attributes() -> dict:
    return {
        "items": {
            key: {
                "value": value,
                "confidence": 1.0,
                "evidence": "人工确认",
                "source": "human",
            }
            for key, value in _labels().items()
        },
        "overall_confidence": 1.0,
    }


def _seed_workflow_product(
    *,
    status: str = "draft",
    with_attributes: bool = True,
    generation_score: int | None = None,
    with_images: bool = False,
) -> tuple[str, str | None]:
    with SessionLocal() as db:
        product = Product(
            id=str(uuid4()),
            sku=f"WF-{uuid4().hex[:8]}",
            title="流程测试样衣",
            status=status,
            attributes=_workflow_attributes() if with_attributes else {},
        )
        db.add(product)
        generation_id = None
        if generation_score is not None:
            generation = Generation(
                id=str(uuid4()),
                product_id=product.id,
                platform="tiktok",
                language="en",
                variant="stable",
                content={"title": "Seamless Bra"},
                compliance_score=generation_score,
            )
            db.add(generation)
            generation_id = generation.id
        if with_images:
            db.add(
                ProductImage(
                    id=str(uuid4()),
                    product_id=product.id,
                    image_url="/media/workflow.png",
                    filename="workflow.png",
                    kind="upload",
                    source="upload",
                    sort_order=0,
                )
            )
        db.commit()
        return product.id, generation_id


def test_workflow_progression_and_step_gates(client, monkeypatch) -> None:
    product = _create_product(client)
    product_id = product["id"]

    workflow = client.get(f"/api/v1/products/{product_id}/workflow")
    assert workflow.status_code == 200, workflow.text
    body = workflow.json()
    assert body["current_step"] == 1
    assert body["steps"][0]["status"] == "current"
    assert body["steps"][1]["locked"] is True
    assert "上传样衣" in body["blocking_reason"]

    blocked = client.post(
        f"/api/v1/products/{product_id}/generate",
        json={"platform": "tiktok", "language": "zh", "variant": "stable"},
    )
    assert blocked.status_code == 409
    assert "识别" in blocked.json()["detail"]

    with SessionLocal() as db:
        stored = db.get(Product, product_id)
        assert stored is not None
        stored.status = "recognized"
        stored.attributes = _workflow_attributes()
        db.commit()

    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["current_step"] == 2
    assert body["steps"][0]["completed"] is True
    assert body["steps"][1]["status"] == "current"

    blocked = client.post(
        f"/api/v1/products/{product_id}/generate",
        json={"platform": "tiktok", "language": "zh", "variant": "stable"},
    )
    assert blocked.status_code == 409
    assert "确认全部属性" in blocked.json()["detail"]

    confirmed = client.post(f"/api/v1/products/{product_id}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["current_step"] == 3
    assert body["steps"][1]["completed"] is True

    generated = client.post(
        f"/api/v1/products/{product_id}/generate",
        json={"platform": "tiktok", "language": "zh", "variant": "stable"},
    )
    assert generated.status_code == 201, generated.text
    generation_id = generated.json()["id"]
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["current_step"] == 4
    assert body["steps"][3]["completed"] is False
    assert body["latest_generation_id"] == generation_id
    assert body["generation_count"] == 1
    assert body["compliance_score"] == 96
    assert body["blocking_reason"] == "请先完成合规检查并确保通过"

    blocked_unconfirmed = client.post(
        f"/api/v1/products/{product_id}/image-set/generate",
        json={"generation_id": generation_id},
    )
    assert blocked_unconfirmed.status_code == 409
    assert blocked_unconfirmed.json()["detail"] == "请先确认对外文案"

    monkeypatch.setattr("app.routes.assess_compliance", _passing_compliance)
    checked = client.post(f"/api/v1/generations/{generation_id}/compliance")
    assert checked.status_code == 200, checked.text
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["current_step"] == 5
    assert body["steps"][3]["completed"] is True
    assert body["blocking_reason"] == "请先确认对外文案"

    confirmed_copy = client.post(f"/api/v1/generations/{generation_id}/confirm")
    assert confirmed_copy.status_code == 200, confirmed_copy.text
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["current_step"] == 6
    assert body["blocking_reason"] == "请先生成套图或上传图片"

    generation = client.get(f"/api/v1/products/{product_id}/generations").json()[0]
    edited_content = dict(generation["content"])
    edited_content["title"] = edited_content["title"] + " (edited)"
    edited = client.patch(
        f"/api/v1/generations/{generation_id}/content?recheck=false",
        json={"content": edited_content},
    )
    assert edited.status_code == 200, edited.text
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["current_step"] == 5
    assert body["steps"][4]["completed"] is False
    assert body["blocking_reason"] == "请先确认对外文案"
    assert client.post(f"/api/v1/generations/{generation_id}/confirm").status_code == 200

    png = _png()
    monkeypatch.setattr(
        "app.routes.build_image_set",
        lambda _generation, _product: [("main", png), ("detail", png)],
    )
    created = client.post(
        f"/api/v1/products/{product_id}/image-set/generate",
        json={"generation_id": generation_id},
    )
    assert created.status_code == 200, created.text
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["current_step"] == 6
    assert body["blocking_reason"] is None
    assert body["images_count"] == 2
    assert all(step["completed"] for step in body["steps"])


def test_workflow_unknown_product_and_generation_gates(client) -> None:
    missing = client.get(f"/api/v1/products/{uuid4()}/workflow")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "样衣不存在"

    missing_compliance = client.post(f"/api/v1/generations/{uuid4()}/compliance")
    assert missing_compliance.status_code == 409
    assert "先生成文案" in missing_compliance.json()["detail"]

    product_id, _ = _seed_workflow_product(status="confirmed")
    no_generation = client.post(
        f"/api/v1/products/{product_id}/image-set/generate",
        json={"generation_id": None},
    )
    assert no_generation.status_code == 409
    assert no_generation.json()["detail"] == "请先生成宣传内容"

    missing_generation = client.post(
        f"/api/v1/products/{product_id}/image-set/generate",
        json={"generation_id": "missing"},
    )
    assert missing_generation.status_code == 404


def test_workflow_reads_legacy_rows_without_migration(client) -> None:
    annotated_id, _ = _seed_workflow_product(
        status="annotated", generation_score=100, with_images=True
    )
    body = client.get(f"/api/v1/products/{annotated_id}/workflow").json()
    assert body["current_step"] == 5
    assert body["blocking_reason"] == "请先确认对外文案"
    assert body["steps"][5]["locked"] is True

    draft_id, _ = _seed_workflow_product(
        status="draft", with_attributes=False, generation_score=100
    )
    body = client.get(f"/api/v1/products/{draft_id}/workflow").json()
    assert body["current_step"] == 1
    assert body["steps"][2]["locked"] is True
    assert body["latest_generation_id"] is not None


def test_batch_generation_and_export_require_previous_steps(client) -> None:
    product = _create_product(client)
    batch = client.post(
        f"/api/v1/products/{product['id']}/generations/batch",
        json={"force": False},
    )
    assert batch.status_code == 409
    assert "识别" in batch.json()["detail"]

    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=96
    )
    exported = client.post(f"/api/v1/generations/{generation_id}/export")
    assert exported.status_code == 200, exported.text


def test_commit_compliance_persists_score_and_rejects_partial(client):
    from app.services.compliance_llm import RULE_SPECS

    _, generation_id = _seed_generation()
    checks = [
        {
            "rule_id": item["rule_id"],
            "category": item["category"],
            "level": "pass",
            "message": "ok",
            "suggestion": "keep",
            "location": item["location"],
        }
        for item in RULE_SPECS
    ]
    response = client.post(
        f"/api/v1/generations/{generation_id}/compliance/commit",
        json={"checks": checks},
    )
    assert response.status_code == 200, response.text
    assert response.json()["score"] == 100
    assert response.json()["export_allowed"] is True

    partial = client.post(
        f"/api/v1/generations/{generation_id}/compliance/commit",
        json={"checks": checks[:1]},
    )
    assert partial.status_code == 422
