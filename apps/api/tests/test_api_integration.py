"""DB-backed integration tests for authentication, permissions and transactions.

Run with a local PostgreSQL (see tests/conftest.py). These tests intentionally
exercise the HTTP layer so that dependency wiring and status codes are covered,
not just the service functions.
"""

from __future__ import annotations

import json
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


def _seed_generation(sku: str | None = None) -> tuple[str, str]:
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
        )
        db.add_all([product, generation])
        db.commit()
        return product.id, generation.id


def _passing_compliance(_generation: Generation) -> dict:
    return {
        "score": 100,
        "export_allowed": True,
        "counts": {"pass": 1, "warn": 0, "high": 0},
        "checks": [],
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
    product_id, _ = _seed_generation()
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
