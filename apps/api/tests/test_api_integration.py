"""DB-backed integration tests for authentication, permissions and transactions.

Run with a local PostgreSQL (see tests/conftest.py). These tests intentionally
exercise the HTTP layer so that dependency wiring and status codes are covered,
not just the service functions.

中文导读（测试分组）
--------------------
1. 鉴权与用户管理：登录失败语义、cookie/Bearer 双通道、仅管理员可管用户；
2. 样衣与上传：重复 SKU 409、删除级联清理、上传白名单；
3. 标注状态机：跨用户隔离、提交校验事务性、驳回重提、不能自审、老数据认领；
4. 套图与导出：生成失败保留旧图、越权删图、导出内容清单；
5. 六步向导门禁：顺序推进、active_generation 切换、409 中文原因、无迁移读老库；
6. 合规提交：服务端重算、单规则复查、改文案清确认；
7. 写接口权限矩阵：未登录 401 / 复核员 403 / 管理员与标注员可用。
"""

from __future__ import annotations

import base64
import hashlib
import json
import zipfile
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image

from app import routes
from app.config import get_settings
from app.db import SessionLocal
from app.models import (
    Annotation,
    ComplianceManualReview,
    Generation,
    KGTextSample,
    Product,
    ProductImage,
)
from app.services import recognition
from app.services.image_edit import (
    MODEL_SHOTS,
    MODEL_SHOTS_LOWER,
    ModelShotResult,
)
from app.services.recognition import _mock_result


def _png(size: tuple[int, int] = (8, 8), color: str = "white") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _add_upload_image(product_id: str, data: bytes, sort_order: int = 0) -> Path:
    """造一张“真实上传图”：文件落盘 + product_images 行，供图片类接口读取。"""
    filename = f"real-{uuid4().hex}.png"
    path = Path(get_settings().storage_dir) / filename
    path.write_bytes(data)
    with SessionLocal() as db:
        db.add(
            ProductImage(
                id=str(uuid4()),
                product_id=product_id,
                image_url=f"/media/{filename}",
                filename=filename,
                kind="upload",
                source="upload",
                sort_order=sort_order,
            )
        )
        db.commit()
    return path


def _add_model_image(
    product_id: str,
    filename: str = "ai-model-front.png",
    color: str = "gray",
    size: tuple[int, int] = (768, 1024),
) -> Path:
    """造一张 AI 正面底图：文件落盘 + kind=model/source=ai 行，供合成接口读取。"""
    path = Path(get_settings().storage_dir) / f"base-{uuid4().hex}.png"
    path.write_bytes(_png(size, color=color))
    with SessionLocal() as db:
        db.add(
            ProductImage(
                id=str(uuid4()),
                product_id=product_id,
                image_url=f"/media/{path.name}",
                filename=filename,
                kind="model",
                source="ai",
                sort_order=1,
            )
        )
        db.commit()
    return path


def _create_women_panty(client, title: str = "低腰蕾丝女裤") -> str:
    response = client.post(
        "/api/v1/products",
        json={
            "sku": f"WP-{uuid4().hex[:8]}",
            "title": title,
            "garment_type": "women_panty",
        },
    )
    assert response.status_code == 201, response.text
    product_id = response.json()["id"]
    # t115：AI 模特/多图编辑入口统一要求当前文案已确认且合规 100；
    # 这里给纯模特测试补一版已确认的 shopee 文案（不触发 TikTok 平台规则）。
    with SessionLocal() as db:
        generation = Generation(
            id=str(uuid4()),
            product_id=product_id,
            platform="shopee",
            language="en",
            variant="stable",
            content=_compliant_content(title, garment_type="women_panty"),
            compliance_score=100,
            content_confirmed_at=datetime.now(UTC),
        )
        db.add(generation)
        db.flush()
        product = db.get(Product, product_id)
        assert product is not None
        product.active_generation_id = generation.id
        db.commit()
    return product_id


def _model_results(
    *failed_keys: str, shots=MODEL_SHOTS
) -> list[ModelShotResult]:
    """造三张角度图的生成结果；failed_keys 里的 key 返回可读错误。

    默认模拟文胸全躯干裁切：正面 1040×1386，侧身 1024×1366；
    女裤传入 shots=MODEL_SHOTS_LOWER 时统一 1152×1536（不裁顶）。
    """
    results: list[ModelShotResult] = []
    for shot in shots:
        if shot.key in failed_keys:
            results.append(ModelShotResult(shot, None, "生图任务超时"))
        else:
            if shots is MODEL_SHOTS_LOWER:
                size = (1152, 1536)
            else:
                size = (1040, 1386) if shot.key == "front" else (1024, 1366)
            results.append(ModelShotResult(shot, _png(size, color="blue"), None))
    return results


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


def _create_product(
    client, sku: str | None = None, headers: dict[str, str] | None = None
) -> dict:
    response = client.post(
        "/api/v1/products",
        json={"sku": sku or f"T-{uuid4().hex[:8]}", "title": "测试样衣"},
        headers=headers,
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
            # t88 起 TikTok 必须选市场；测试种子用 TH，避免 GLOBAL 被闸门拦下。
            market_region="TH",
        )
        generation = Generation(
            id=str(uuid4()),
            product_id=product.id,
            platform="tiktok",
            language="en",
            variant="stable",
            content=_compliant_content(),
            compliance_score=compliance_score,
            content_confirmed_at=(
                datetime.now(UTC) if compliance_score == 100 else None
            ),
        )
        db.add_all([product, generation])
        db.commit()
        return product.id, generation.id


def _set_compliant_content(generation_id: str) -> None:
    """给种子 generation 补齐可通过本地规则轨的文案（成分/尺码/原产地）。"""
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.content = {
            "title": "Seamless Bra",
            "description": "Measure your underbust and bust. Made in China.",
            "bullets": ["Breathable stretch fabric"],
            "keywords": ["seamless bra"],
            "fabric": "Nylon 82% / Spandex 18%",
            "care": "Hand wash cold / Line dry",
            "size_chart": [{"size": "M", "underbust": "73-77", "bust": "83-87"}],
        }
        db.commit()


def _compliant_content(
    title: str = "Seamless Bra", garment_type: str = "bra"
) -> dict:
    """测试种子用的合规文案：满足本地规则轨（成分/尺码/原产地/洗护）。"""
    if garment_type == "women_panty":
        size_chart = [
            {"size": "M", "waist": "67-71", "hip": "91-95"},
        ]
    elif garment_type == "men_panty":
        size_chart = [
            {"size": "M", "waist": "75-79", "hip": "93-97"},
        ]
    else:
        size_chart = [{"size": "M", "underbust": "73-77", "bust": "83-87"}]
    return {
        "title": title,
        "description": "Measure your underbust and bust. Made in China.",
        "bullets": ["Breathable stretch fabric"],
        "keywords": ["seamless bra"],
        "fabric": "Nylon 82% / Spandex 18%",
        "care": "Hand wash cold / Line dry",
        "size_chart": size_chart,
    }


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


# 保护登录失败语义：错密码 401、停用账号 403、管理员不能把自己降级 400。
# 为什么：最后一条防止唯一管理员误操作把系统锁死。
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


# 保护双通道鉴权：登录同时返回 Bearer token 并写 HttpOnly cookie；
# /auth/me 两种方式都认，匿名 401，logout 后 cookie 失效。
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


# 保护用户管理权限：未登录 401、标注员 403、管理员可列/建/改；
# 重名 409、改不存在用户 404。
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


# 保护唯一约束的业务映射：重复 SKU 必须是 409 + 中文提示，而不是数据库 500。
def test_duplicate_sku_returns_409_instead_of_500(client, auth) -> None:
    client.headers.update(auth["admin"])
    sku = f"DUP-{uuid4().hex[:8]}"
    first = _create_product(client, sku=sku)
    assert first["sku"] == sku

    duplicate = client.post(
        "/api/v1/products", json={"sku": sku, "title": "重复 SKU"}
    )
    assert duplicate.status_code == 409
    assert "SKU" in duplicate.json()["detail"]
    assert len(client.get("/api/v1/products", params={"limit": 50}).json()) == 1


# 保护管理员删除：未登录 401、非管理员 403、admin 204；
# 删除后产品 404、图片行清零、磁盘媒体文件也被删（不可恢复）。
def test_delete_product_requires_admin_and_cleans_children(client, auth) -> None:
    product = _create_product(client, headers=auth["admin"])
    product_id = product["id"]

    uploaded = client.post(
        f"/api/v1/products/{product_id}/images",
        files={"file": ("main.png", _png(), "image/png")},
        headers=auth["admin"],
    )
    assert uploaded.status_code in (200, 201), uploaded.text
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
    assert client.get(f"/api/v1/products/{product_id}").status_code == 401
    assert client.get(f"/api/v1/products/{product_id}", headers=auth["admin"]).status_code == 404
    assert not media_path.exists()
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=product_id).count() == 0


def test_batch_delete_products_cascades_reports_partial_and_dedupes(
    client, auth, users
) -> None:
    """批量删除样衣：admin 任意、labeler 仅待标注/自己的草稿、去重、部分不存在、级联与媒体清理。"""
    admin = auth["admin"]
    first = _create_product(client, headers=admin)
    second = _create_product(client, headers=admin)
    keep = _create_product(client, headers=admin)
    first_id, second_id, keep_id = first["id"], second["id"], keep["id"]
    media_path = _add_upload_image(first_id, _png())

    # 给第一条造 Generation / Annotation / KGTextSample，验证删除 Product 时
    # 显式删除的三张表与数据库级联的 KG 语料都被清掉。
    with SessionLocal() as db:
        generation = Generation(
            id=str(uuid4()),
            product_id=first_id,
            platform="shopee",
            language="en",
            variant="stable",
            content={"title": "批量删除测试"},
        )
        db.add(generation)
        db.add(
            Annotation(
                id=str(uuid4()),
                product_id=first_id,
                labels=_labels(),
                status="draft",
                labeler="测试标注员",
                labeler_id=users["labeler"]["id"],
            )
        )
        db.add(
            KGTextSample(
                id=str(uuid4()),
                product_id=first_id,
                category="bra",
                text="无钢圈文胸",
                entities=[],
                relations=[],
            )
        )
        db.commit()

    missing = str(uuid4())
    # labeler 不能删 workflow 样衣；批量接口按条目返回 failed，而不是整批 403。
    response = client.post(
        "/api/v1/products/batch-delete",
        json={"ids": [keep_id, missing]},
        headers=auth["labeler"],
    )
    assert response.status_code == 200
    assert response.json()["deleted_ids"] == []
    assert response.json()["not_found_ids"] == [missing]
    assert response.json()["failed"][0]["detail"] == "没有权限删除该样衣"
    response = client.post(
        "/api/v1/products/batch-delete",
        json={"ids": [first_id]},
    )
    assert response.status_code == 401
    assert (
        client.post(
            "/api/v1/products/batch-delete", json={"ids": []}, headers=admin
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/products/batch-delete",
            json={"ids": [str(uuid4()) for _ in range(101)]},
            headers=admin,
        ).status_code
        == 422
    )

    response = client.post(
        "/api/v1/products/batch-delete",
        json={"ids": [first_id, missing, second_id, first_id]},
        headers=admin,
    )
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "deleted_ids": [first_id, second_id],
        "not_found_ids": [missing],
        "failed": [],
    }
    assert client.get(f"/api/v1/products/{first_id}", headers=admin).status_code == 404
    assert client.get(f"/api/v1/products/{second_id}", headers=admin).status_code == 404
    assert client.get(f"/api/v1/products/{keep_id}", headers=admin).status_code == 200
    assert not media_path.exists()
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=first_id).count() == 0
        assert db.query(Generation).filter_by(product_id=first_id).count() == 0
        assert db.query(Annotation).filter_by(product_id=first_id).count() == 0
        assert db.query(KGTextSample).filter_by(product_id=first_id).count() == 0


def test_labeler_can_delete_pending_annotation_product(client, auth) -> None:
    """labeler 可删除待标注队列中的无主 annotation 样本（无 Annotation 行）。"""
    product_id = str(uuid4())
    with SessionLocal() as db:
        db.add(
            Product(
                id=product_id,
                sku=f"T-{uuid4().hex[:8]}",
                title="待标注样本",
                attributes={},
                dataset_type="annotation",
                garment_type="women_panty",
                status="draft",
            )
        )
        db.commit()
    response = client.delete(
        f"/api/v1/products/{product_id}", headers=auth["labeler"]
    )
    assert response.status_code == 204
    assert client.get(f"/api/v1/products/{product_id}", headers=auth["admin"]).status_code == 404


def test_batch_delete_products_reports_failure_and_continues(
    client, auth, monkeypatch
) -> None:
    """单条 DB 异常只回滚该条并进 failed；已删除的 id 不回滚。"""
    admin = auth["admin"]
    first_id = _create_product(client, headers=admin)["id"]
    second_id = _create_product(client, headers=admin)["id"]
    original = routes._delete_product_record

    def flaky(db, product_id):
        if product_id == second_id:
            raise RuntimeError("模拟数据库失败")
        return original(db, product_id)

    monkeypatch.setattr(routes, "_delete_product_record", flaky)
    response = client.post(
        "/api/v1/products/batch-delete",
        json={"ids": [first_id, second_id]},
        headers=admin,
    )
    assert response.status_code == 200
    assert response.json() == {
        "deleted_ids": [first_id],
        "not_found_ids": [],
        "failed": [{"id": second_id, "detail": "删除失败，请稍后重试"}],
    }
    assert client.get(f"/api/v1/products/{first_id}", headers=admin).status_code == 404
    assert client.get(f"/api/v1/products/{second_id}", headers=admin).status_code == 200


def test_annotation_product_dedupes_same_image(client, auth) -> None:
    """标注数据集按图片内容哈希查重：同图只建一条，workflow 不拦截。"""
    admin = auth["admin"]
    uploaded = client.post(
        "/api/v1/uploads",
        files={"file": ("same.png", _png(), "image/png")},
        headers=admin,
    )
    assert uploaded.status_code in (200, 201), uploaded.text
    image_url = uploaded.json()["url"]
    first = client.post(
        "/api/v1/products",
        json={
            "title": "重复图片",
            "image_url": image_url,
            "garment_type": "women_panty",
            "dataset_type": "annotation",
        },
        headers=admin,
    )
    assert first.status_code == 201
    duplicate = client.post(
        "/api/v1/products",
        json={
            "title": "重复图片",
            "image_url": image_url,
            "garment_type": "women_panty",
            "dataset_type": "annotation",
        },
        headers=admin,
    )
    assert duplicate.status_code == 409
    assert "已存在标注任务" in duplicate.json()["detail"]
    workflow = client.post(
        "/api/v1/products",
        json={"title": "工作流同图", "image_url": image_url, "dataset_type": "workflow"},
        headers=admin,
    )
    assert workflow.status_code == 201


# ------------------------------------------------------------------------- uploads


# 保护上传白名单三道校验：扩展名（.gif 400）、真实内容（假 PNG 400）、
# 体积上限 10MB（413）；合法图片可通过 /media 访问。
def test_upload_validates_extension_content_and_size(client, auth) -> None:
    client.headers.update(auth["admin"])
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


# 保护标注数据隔离：标注员只能读写自己的任务，复核员看不到草稿，
# 统计接口必须登录。
def test_annotation_cross_user_access_is_rejected(client, auth, users) -> None:
    product = _create_product(client, headers=auth["admin"])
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


# 数据隔离：六步工作台上传的样衣不能进入标注队列；标注上传单独标记。
def test_workflow_product_is_not_added_to_annotation_queue(client, auth) -> None:
    workflow = _create_product(client, headers=auth["admin"])
    annotation = client.post(
        "/api/v1/products",
        json={
            "sku": f"ANN-{uuid4().hex[:8]}",
            "title": "标注数据集样衣",
            "dataset_type": "annotation",
        },
        headers=auth["admin"],
    )
    assert annotation.status_code == 201, annotation.text
    annotation_id = annotation.json()["id"]

    queue = client.get("/api/v1/annotations/queue?status=all", headers=auth["admin"])
    assert queue.status_code == 200
    queue_ids = {item["product"]["id"] for item in queue.json()}
    assert workflow["id"] not in queue_ids
    assert annotation_id in queue_ids

    # 工作台列表也不展示标注样本。
    products = client.get("/api/v1/products", headers=auth["admin"])
    assert products.status_code == 200
    product_ids = {item["id"] for item in products.json()}
    assert workflow["id"] in product_ids
    assert annotation_id not in product_ids


# 保护提交的事务性：8 项必填只填 1 项时 422，且数据库不能留下半条标注。
def test_submit_validation_does_not_persist_partial_annotation(client, auth) -> None:
    client.headers.update(auth["admin"])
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


# 保护标注状态机与导出闸门：draft→submitted→reviewed；驳回必须写原因；
# 被驳回后编辑要重置为 draft 并清 reviewer；导出只含已复核数据。
# fixture：users 里的 labeler/labeler2/reviewer 三个身份。
def test_submit_review_reject_resubmit_and_export(client, auth, users) -> None:
    client.headers.update(auth["admin"])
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


def test_annotation_export_includes_evidence_fields(client, auth) -> None:
    """reviewed 导出必须带证据链字段，供 KG 脚本默认 strict 校验。"""
    client.headers.update(auth["admin"])
    image_bytes = _png()
    filename = f"sha-{uuid4().hex}.png"
    (Path(get_settings().storage_dir) / filename).write_bytes(image_bytes)
    created = client.post(
        "/api/v1/products",
        json={
            "sku": f"T-{uuid4().hex[:8]}",
            "title": "证据链样衣",
            "dataset_type": "annotation",
            "image_url": f"/media/{filename}",
        },
        headers=auth["admin"],
    )
    assert created.status_code == 201, created.text
    product_id = created.json()["id"]

    assert (
        client.put(
            f"/api/v1/annotations/{product_id}",
            json={"labels": _labels()},
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/annotations/{product_id}/submit",
            json={"labels": _labels()},
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    reviewed = client.post(
        f"/api/v1/annotations/{product_id}/review",
        json={"decision": "reviewed"},
        headers=auth["reviewer"],
    )
    assert reviewed.status_code == 200, reviewed.text

    export = client.get("/api/v1/annotations/export", headers=auth["reviewer"])
    assert export.status_code == 200
    record = json.loads(export.text.strip())
    assert record["annotation_id"]
    assert record["dataset_type"] == "annotation"
    assert record["reviewed_at"]
    assert record["split"] == "train"
    assert record["image_sha256"] == hashlib.sha256(image_bytes).hexdigest()


def test_annotation_structured_fields_validation_and_export(client, auth, users) -> None:
    """材质/洗护/尺码三个选填字段：字段定义、校验、落库与 reviewed 导出都要带。"""
    fields = client.get(
        "/api/v1/annotations/fields?garment_type=women_panty",
        headers=auth["labeler"],
    )
    assert fields.status_code == 200
    field_keys = {item["key"] for item in fields.json()["fields"]}
    assert field_keys == {
        "category", "waist_type", "fit", "fabric", "craft", "style", "gusset",
        "selling_points", "material_composition", "care_instructions", "size_range",
    }

    created = client.post(
        "/api/v1/products",
        json={
            "sku": f"ANN-{uuid4().hex[:8]}",
            "title": "结构化标注样衣",
            "dataset_type": "annotation",
        },
        headers=auth["admin"],
    )
    assert created.status_code == 201, created.text
    product_id = created.json()["id"]

    # 材质成分必须含数字百分比；空白的洗护/超长尺码也不允许落库。
    invalid = client.put(
        f"/api/v1/annotations/{product_id}",
        json={"labels": _labels(material_composition="锦纶/氨纶")},
        headers=auth["labeler"],
    )
    assert invalid.status_code == 422
    assert "材质成分" in invalid.json()["detail"]
    assert (
        client.put(
            f"/api/v1/annotations/{product_id}",
            json={"labels": _labels(care_instructions="   ")},
            headers=auth["labeler"],
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/annotations/{product_id}",
            json={"labels": _labels(size_range="S" * 65)},
            headers=auth["labeler"],
        ).status_code
        == 422
    )
    with SessionLocal() as db:
        assert db.query(Annotation).filter_by(product_id=product_id).count() == 0

    structured = {
        "material_composition": "锦纶82%/氨纶18%",
        "care_instructions": "手洗、不可漂白、阴凉处晾干",
        "size_range": "S-XL",
    }
    saved = client.put(
        f"/api/v1/annotations/{product_id}",
        json={"labels": _labels(**structured)},
        headers=auth["labeler"],
    )
    assert saved.status_code == 200, saved.text
    for key, value in structured.items():
        assert saved.json()["labels"][key] == value
    assert saved.json()["labeler_username"] == users["labeler"]["username"]
    assert (
        saved.json()["labeler_display_name"] == users["labeler"]["display_name"]
    )

    detail = client.get(
        f"/api/v1/annotations/{product_id}", headers=auth["labeler"]
    )
    assert detail.status_code == 200
    assert detail.json()["annotation"]["labels"]["size_range"] == "S-XL"

    assert (
        client.post(
            f"/api/v1/annotations/{product_id}/submit",
            json={"labels": _labels(**structured)},
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    reviewed = client.post(
        f"/api/v1/annotations/{product_id}/review",
        json={"decision": "reviewed"},
        headers=auth["reviewer"],
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["labeler_username"] == "labeler"

    export = client.get("/api/v1/annotations/export", headers=auth["reviewer"])
    assert export.status_code == 200
    record = json.loads(export.text.strip())
    for key, value in structured.items():
        assert record["labels"][key] == value


@pytest.mark.parametrize(
    ("garment_type", "labels", "bad_field"),
    [
        (
            "bra",
            _labels(selling_points="聚拢 / 透气 / 舒适"),
            "cup",
        ),
        (
            "women_panty",
            {
                "category": "女裤",
                "waist_type": "高腰",
                "fit": "三角裤",
                "fabric": "棉/氨纶",
                "craft": "蕾丝拼接",
                "style": "休闲",
                "gusset": "纯棉裆",
                "selling_points": "透气 / 无痕 / 舒适",
            },
            "waist_type",
        ),
        (
            "men_panty",
            {
                "category": "男裤",
                "waist_type": "中腰",
                "fit": "平角裤",
                "fabric": "冰丝",
                "craft": "U凸立体",
                "style": "休闲",
                "gusset": "U凸",
                "selling_points": "透气 / 不勒 / 支撑",
            },
            "waist_type",
        ),
    ],
)
def test_annotation_option_values_are_validated_per_category(
    client, auth, garment_type: str, labels: dict[str, str], bad_field: str
) -> None:
    """三品类词条保护：跨类目值与不存在的卖点必须在保存/提交时 422。"""
    fields = client.get(
        f"/api/v1/annotations/fields?garment_type={garment_type}",
        headers=auth["labeler"],
    )
    assert fields.status_code == 200
    field_map = {item["key"]: item for item in fields.json()["fields"]}
    for key, value in labels.items():
        field = field_map[key]
        if key == "selling_points":
            assert all(part in field["options"] for part in value.split(" / "))
        else:
            assert value in field["options"], (garment_type, key, value)

    created = client.post(
        "/api/v1/products",
        json={
            "sku": f"ANN-{uuid4().hex[:8]}",
            "title": f"{garment_type} 词条校验样衣",
            "garment_type": garment_type,
            "dataset_type": "annotation",
        },
        headers=auth["admin"],
    )
    assert created.status_code == 201, created.text
    product_id = created.json()["id"]

    bad = dict(labels)
    bad[bad_field] = "不在词条里的值"
    response = client.put(
        f"/api/v1/annotations/{product_id}",
        json={"labels": bad},
        headers=auth["labeler"],
    )
    assert response.status_code == 422
    assert "不在允许词条中" in response.json()["detail"]
    with SessionLocal() as db:
        assert db.query(Annotation).filter_by(product_id=product_id).count() == 0

    bad_points = dict(labels)
    bad_points["selling_points"] = "透气 / 不存在的卖点"
    response = client.put(
        f"/api/v1/annotations/{product_id}",
        json={"labels": bad_points},
        headers=auth["labeler"],
    )
    assert response.status_code == 422
    assert "卖点" in response.json()["detail"]

    saved = client.put(
        f"/api/v1/annotations/{product_id}",
        json={"labels": labels, "notes": "词条校验"},
        headers=auth["labeler"],
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["labels"] == labels

    # 提交接口也单独校验，防止旧草稿/脚本绕过保存接口直接提交非法值。
    invalid_submit = client.post(
        f"/api/v1/annotations/{product_id}/submit",
        json={"labels": bad},
        headers=auth["labeler"],
    )
    assert invalid_submit.status_code == 422
    assert "不在允许词条中" in invalid_submit.json()["detail"]

    submitted = client.post(
        f"/api/v1/annotations/{product_id}/submit",
        json={"labels": labels},
        headers=auth["labeler"],
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"


def test_annotation_stats_and_queue_follow_role_visibility(client, auth) -> None:
    """stats 与 queue 必须按 labeler/reviewer/admin 同一口径，rejected 单独计数。"""

    def create_annotation_product(title: str) -> str:
        response = client.post(
            "/api/v1/products",
            json={
                "sku": f"ANN-{uuid4().hex[:8]}",
                "title": title,
                "dataset_type": "annotation",
            },
            headers=auth["admin"],
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def save_and_submit(product_id: str, who: str) -> None:
        assert (
            client.put(
                f"/api/v1/annotations/{product_id}",
                json={"labels": _labels()},
                headers=auth[who],
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/annotations/{product_id}/submit",
                json={"labels": _labels()},
                headers=auth[who],
            ).status_code
            == 200
        )

    none_id = create_annotation_product("未标注")
    draft1_id = create_annotation_product("草稿一")
    rejected_id = create_annotation_product("被驳回")
    submitted_id = create_annotation_product("待复核")
    reviewed_id = create_annotation_product("已复核")
    draft2_id = create_annotation_product("草稿二")

    assert (
        client.put(
            f"/api/v1/annotations/{draft1_id}",
            json={"labels": _labels()},
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/v1/annotations/{draft2_id}",
            json={"labels": _labels()},
            headers=auth["labeler2"],
        ).status_code
        == 200
    )
    save_and_submit(rejected_id, "labeler")
    assert (
        client.post(
            f"/api/v1/annotations/{rejected_id}/review",
            json={"decision": "rejected", "note": "请补材质成分"},
            headers=auth["reviewer"],
        ).status_code
        == 200
    )
    save_and_submit(submitted_id, "labeler")
    save_and_submit(reviewed_id, "labeler")
    assert (
        client.post(
            f"/api/v1/annotations/{reviewed_id}/review",
            json={"decision": "reviewed"},
            headers=auth["reviewer"],
        ).status_code
        == 200
    )

    labeler_stats = client.get(
        "/api/v1/annotations/stats", headers=auth["labeler"]
    ).json()
    assert labeler_stats == {
        "total": 5,
        "pending": 3,
        "draft": 2,
        "rejected": 1,
        "submitted": 1,
        "reviewed": 1,
    }
    labeler_pending = client.get(
        "/api/v1/annotations/queue?status=pending", headers=auth["labeler"]
    )
    assert labeler_pending.status_code == 200
    assert {item["product"]["id"] for item in labeler_pending.json()} == {
        none_id,
        draft1_id,
        rejected_id,
    }
    labeler_rejected = client.get(
        "/api/v1/annotations/queue?status=rejected", headers=auth["labeler"]
    ).json()
    assert [item["product"]["id"] for item in labeler_rejected] == [rejected_id]
    assert labeler_rejected[0]["annotation"]["labeler_username"] == "labeler"

    labeler2_stats = client.get(
        "/api/v1/annotations/stats", headers=auth["labeler2"]
    ).json()
    assert labeler2_stats["total"] == 2
    assert labeler2_stats["pending"] == 2
    assert labeler2_stats["rejected"] == 0
    assert {
        item["product"]["id"]
        for item in client.get(
            "/api/v1/annotations/queue?status=pending", headers=auth["labeler2"]
        ).json()
    } == {none_id, draft2_id}

    reviewer_stats = client.get(
        "/api/v1/annotations/stats", headers=auth["reviewer"]
    ).json()
    assert reviewer_stats == {
        "total": 2,
        "pending": 1,
        "draft": 0,
        "rejected": 0,
        "submitted": 1,
        "reviewed": 1,
    }
    reviewer_pending = client.get(
        "/api/v1/annotations/queue?status=pending", headers=auth["reviewer"]
    ).json()
    assert {item["product"]["id"] for item in reviewer_pending} == {submitted_id}
    assert (
        client.get(
            "/api/v1/annotations/queue?status=rejected", headers=auth["reviewer"]
        ).json()
        == []
    )

    admin_stats = client.get(
        "/api/v1/annotations/stats", headers=auth["admin"]
    ).json()
    assert admin_stats == {
        "total": 6,
        "pending": 4,
        "draft": 3,
        "rejected": 1,
        "submitted": 1,
        "reviewed": 1,
    }
    admin_pending = client.get(
        "/api/v1/annotations/queue?status=pending", headers=auth["admin"]
    ).json()
    assert {item["product"]["id"] for item in admin_pending} == {
        none_id,
        draft1_id,
        rejected_id,
        draft2_id,
    }


# 保护“不能自审”：复核员对自己标的样本 review 必须 403。
def test_reviewer_cannot_review_own_annotation(client, auth, users) -> None:
    client.headers.update(auth["admin"])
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


# 保护套图生成的原子性：新一次生成失败时，上一套图和文件要保持可用。
def test_image_set_failure_keeps_previous_set(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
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


# ----------------------------------------------------------------- image set


def _five_standard_images(png: bytes) -> list[tuple[str, bytes]]:
    return [
        (kind, png)
        for kind in ("main", "selling", "material", "size", "scene")
    ]


# 保护收敛后的主契约：标准套图端点只落 5 张 kind=main/selling/material/size/scene，
# 不再生成 background。请求里故意带旧字段 scene，验证 Pydantic 忽略多余字段、不 422。
def test_image_set_generate_returns_only_five_standard_images(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    png = _png()
    monkeypatch.setattr(
        "app.routes.build_image_set",
        lambda _generation, _product: _five_standard_images(png),
    )

    response = client.post(
        f"/api/v1/products/{product_id}/image-set/generate",
        json={"scene": "home"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["kind"] for item in body] == [
        "main",
        "selling",
        "material",
        "size",
        "scene",
    ]
    assert all(item["source"] == "generated" for item in body)
    assert all(item["kind"] != "background" for item in body)

    with SessionLocal() as db:
        rows = (
            db.query(ProductImage)
            .filter_by(product_id=product_id, source="generated")
            .order_by(ProductImage.sort_order)
            .all()
        )
        assert len(rows) == 5
        assert [row.kind for row in rows] == [
            "main",
            "selling",
            "material",
            "size",
            "scene",
        ]


# 保护下线语义：组合入口已删除，旧客户端再 POST 必须得到 404，而不是 405 或半套结果。
def test_image_set_with_background_endpoint_is_removed(client, auth) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    response = client.post(
        f"/api/v1/products/{product_id}/image-set/generate-with-background",
        json={"scene": "home"},
    )
    assert response.status_code == 404


# 保护容量边界：标准套图只占 5 张，16 张上传图时 16 + 5 > 20，必须在生成前 400；
# 15 张时恰好 20，允许生成。组合接口删除后，这条规则不再为背景预留第 6 张。
def test_image_set_generate_enforces_twenty_image_capacity(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    png = _png()
    monkeypatch.setattr(
        "app.routes.build_image_set",
        lambda _generation, _product: _five_standard_images(png),
    )
    with SessionLocal() as db:
        for index in range(16):
            db.add(
                ProductImage(
                    id=str(uuid4()),
                    product_id=product_id,
                    image_url=f"/media/capacity-{index}.png",
                    filename=f"capacity-{index}.png",
                    kind="upload",
                    source="upload",
                    sort_order=index,
                )
            )
        db.commit()

    blocked = client.post(f"/api/v1/products/{product_id}/image-set/generate")
    assert blocked.status_code == 400, blocked.text
    assert "20" in blocked.json()["detail"]
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=product_id).count() == 16

    with SessionLocal() as db:
        extra = (
            db.query(ProductImage)
            .filter_by(product_id=product_id, source="upload")
            .order_by(ProductImage.sort_order.desc())
            .first()
        )
        assert extra is not None
        db.delete(extra)
        db.commit()

    allowed = client.post(f"/api/v1/products/{product_id}/image-set/generate")
    assert allowed.status_code == 200, allowed.text
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=product_id).count() == 20


# 保护固定三张契约：一次请求返回正面/35°/65° 三张全躯干图，按顺序追加到图库；
# 原图必须选“用户上传的真实商品图”，不能拿 AI 生成的主图二次生成；
# 响应必须带 images、review_required=True 和人工复核 warning，旧的单张扁平字段不再返回。
def test_model_image_generates_three_full_torso_angles(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    with SessionLocal() as db:
        db.add(
            ProductImage(
                id=str(uuid4()),
                product_id=product_id,
                image_url="/media/generated-main.png",
                filename="generated-main.png",
                kind="main",
                source="generated",
                sort_order=0,
            )
        )
        db.commit()
    upload_png = _png(color="red")
    _add_upload_image(product_id, upload_png, sort_order=5)
    seen: dict[str, object] = {}

    def fake_generate(
        source: bytes, extra: str | None = None, **_kwargs
    ) -> list[ModelShotResult]:
        seen.update(source=source, extra=extra)
        return _model_results()

    monkeypatch.setattr("app.routes.generate_model_images", fake_generate)
    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate",
        json={"prompt": "暖光氛围"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert "kind" not in body  # 旧单张扁平响应已下线
    assert body["review_required"] is True
    assert "侧身角度为模型近似值" in body["warning"]
    assert [image["kind"] for image in body["images"]] == ["model", "model", "model"]
    assert all(image["source"] == "ai" for image in body["images"])
    assert [image["filename"] for image in body["images"]] == [
        "ai-model-front.png",
        "ai-model-angle35.png",
        "ai-model-angle65.png",
    ]
    assert [image["sort_order"] for image in body["images"]] == [6, 7, 8]
    assert seen == {"source": upload_png, "extra": "暖光氛围"}

    expected_sizes = [(1040, 1386), (1024, 1366), (1024, 1366)]
    for image, expected in zip(body["images"], expected_sizes, strict=True):
        path = Path(get_settings().storage_dir) / image["image_url"].removeprefix("/media/")
        assert path.is_file()
        with Image.open(path) as opened:
            assert opened.size == expected
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=product_id, kind="model").count() == 3


# 保护部分失败语义：单张失败不整批 500，成功几张返回几张；
# warning 要指出失败的是哪张（侧身 35°）以及失败原因，已有图片不动。
def test_model_image_partial_failure_returns_successes_with_warning(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    _add_upload_image(product_id, _png(color="white"))
    monkeypatch.setattr(
        "app.routes.generate_model_images",
        lambda _source, _extra=None, **_kwargs: _model_results("angle35"),
    )

    # 只传空 body：证明新契约不再要求任何场景/角度入参。
    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(body["images"]) == 2
    assert [image["filename"] for image in body["images"]] == [
        "ai-model-front.png",
        "ai-model-angle65.png",
    ]
    assert "侧身约 35°" in body["warning"]
    assert "1/3" in body["warning"]
    assert "侧身角度为模型近似值" in body["warning"]
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=product_id, kind="model").count() == 2


# 保护全失败语义：三张都失败时没有可交付图片，返回 502 可读原因，
# 不写任何 model 行/文件；已有套图不受影响。
def test_model_image_all_shots_fail_returns_502(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    _add_upload_image(product_id, _png(color="white"))
    monkeypatch.setattr(
        "app.routes.generate_model_images",
        lambda _source, _extra=None, **_kwargs: _model_results(
            "front", "angle35", "angle65"
        ),
    )

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate",
        json={"scene": "studio"},
    )
    assert response.status_code == 502, response.text
    assert "AI 模特图生成失败" in response.json()["detail"]
    assert "正面全躯干" in response.json()["detail"]
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=product_id, kind="model").count() == 0
    model_dir = Path(get_settings().storage_dir) / "models" / product_id
    assert not model_dir.exists() or not any(model_dir.iterdir())


# 保护旧字段兼容：请求体已不声明 scene；旧客户端仍传时 Pydantic 忽略，不能 422。
def test_model_image_ignores_legacy_scene_field(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    _add_upload_image(product_id, _png(color="white"))
    monkeypatch.setattr(
        "app.routes.generate_model_images",
        lambda _source, _extra=None, **_kwargs: _model_results(),
    )

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate",
        json={"scene": "home"},
    )
    assert response.status_code == 201, response.text
    assert len(response.json()["images"]) == 3


# 保护 +3 预检：18 或 20 张时，剩余容量不足 3 张，必须在调用模型前 400，
# 不能先生成 2 张再发现第 3 张超限。
@pytest.mark.parametrize("existing", [18, 20])
def test_model_image_rejects_when_three_shots_would_exceed(
    client, auth, existing: int
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    for index in range(existing):
        _add_upload_image(product_id, _png(), sort_order=index)

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 400, response.text
    assert "20" in response.json()["detail"]
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=product_id).count() == existing


# 边界保护：17 张 + 3 张恰好 20，证明上限按 +3 预检而不是“>=17 就拒绝”。
def test_model_image_allows_exactly_twenty_with_three(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    for index in range(17):
        _add_upload_image(product_id, _png(), sort_order=index)
    monkeypatch.setattr(
        "app.routes.generate_model_images",
        lambda _source, _extra=None, **_kwargs: _model_results(),
    )

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 201, response.text
    with SessionLocal() as db:
        assert db.query(ProductImage).filter_by(product_id=product_id).count() == 20


# 保护“只识别一次”：三张图共用同一份 detail_policy，不能每张都调视觉模型。
# 74d 的白点只算 back_only，摘要里不能出现“正面装饰”。
def test_model_image_analyzes_details_once_and_returns_policy(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    upload_path = _add_upload_image(product_id, _png(color="white"))
    analysis = {
        "front_details": [
            {"type": "logo", "description": "胸前小标", "location": "鸡心"}
        ],
        "back_only_details": [
            {
                "type": "rhinestone",
                "description": "白色点状内衬",
                "location": "领口内侧后片",
            }
        ],
        "has_front_decoration": False,
        "has_front_logo": True,
        "confidence": 0.95,
        "evidence": "白点只在领口开口内侧，前片无同款装饰",
        "model": "qwen3.7-plus",
        "fallback": False,
    }
    calls: list[str] = []
    seen: dict[str, object] = {}

    def fake_analyze(image_url: str) -> dict:
        calls.append(image_url)
        return analysis

    def fake_generate(source: bytes, extra: str | None = None, **kwargs) -> list[ModelShotResult]:
        seen["detail_analysis"] = kwargs.get("detail_analysis")
        return _model_results()

    monkeypatch.setattr("app.routes.analyze_details_safe", fake_analyze)
    monkeypatch.setattr("app.routes.generate_model_images", fake_generate)

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(calls) == 1
    assert Path(calls[0]).resolve() == upload_path.resolve()
    assert seen["detail_analysis"] is analysis
    assert body["detail_policy"] == {
        "has_front_decoration": False,
        "has_front_logo": True,
        "back_only_types": ["rhinestone"],
        "confidence": 0.95,
    }
    assert "正面装饰需人工比对" not in body["warning"]


# 正面真有装饰：warning 必须要求人工比对保留/新增，review_required 保持 true。
def test_model_image_warns_on_front_decoration(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    _add_upload_image(product_id, _png(color="white"))
    analysis = {
        "front_details": [
            {"type": "print", "description": "杯面小碎花", "location": "两个杯面"}
        ],
        "back_only_details": [],
        "has_front_decoration": True,
        "has_front_logo": False,
        "confidence": 0.9,
        "fallback": False,
    }
    monkeypatch.setattr(
        "app.routes.analyze_details_safe", lambda _url: analysis
    )
    monkeypatch.setattr(
        "app.routes.generate_model_images",
        lambda _source, _extra=None, **_kwargs: _model_results(),
    )

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["review_required"] is True
    assert "正面装饰需人工比对是否保留/是否新增" in body["warning"]
    assert body["detail_policy"]["has_front_decoration"] is True


# 低置信（<0.7）即使没识别出正面装饰，也要提示人工比对，不能静默放过。
def test_model_image_warns_on_low_detail_confidence(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    _add_upload_image(product_id, _png(color="white"))
    analysis = {
        "front_details": [],
        "back_only_details": [{"type": "lace", "description": "后片蕾丝", "location": "后片"}],
        "has_front_decoration": False,
        "has_front_logo": False,
        "confidence": 0.6,
        "fallback": False,
    }
    monkeypatch.setattr(
        "app.routes.analyze_details_safe", lambda _url: analysis
    )
    monkeypatch.setattr(
        "app.routes.generate_model_images",
        lambda _source, _extra=None, **_kwargs: _model_results(),
    )

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert "正面装饰需人工比对是否保留/是否新增" in body["warning"]
    assert body["detail_policy"]["confidence"] == 0.6


# 识别失败/超时：仍生成 3 张，warning 明确“装饰归属未识别”，不阻断接口。
def test_model_image_warns_when_detail_detection_falls_back(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    _add_upload_image(product_id, _png(color="white"))
    fallback = {
        "front_details": [],
        "back_only_details": [],
        "has_front_decoration": False,
        "has_front_logo": False,
        "confidence": 0.0,
        "fallback": True,
        "fallback_reason": "视觉细节识别失败：超时",
    }
    monkeypatch.setattr(
        "app.routes.analyze_details_safe", lambda _url: fallback
    )
    monkeypatch.setattr(
        "app.routes.generate_model_images",
        lambda _source, _extra=None, **_kwargs: _model_results(),
    )

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(body["images"]) == 3
    assert "装饰归属未识别，需人工复核" in body["warning"]
    assert body["detail_policy"] == {
        "has_front_decoration": False,
        "has_front_logo": False,
        "back_only_types": [],
        "confidence": 0.0,
    }


# 识别入口本身抛异常（不是返回 fallback）也不能阻断：说明包装层有兜底。
def test_model_image_survives_analysis_entry_exception(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_generation(compliance_score=100)
    _add_upload_image(product_id, _png(color="white"))

    def boom(_url: str) -> dict:
        raise RuntimeError("识别入口超时")

    monkeypatch.setattr("app.routes.analyze_details_safe", boom)
    monkeypatch.setattr(
        "app.routes.generate_model_images",
        lambda _source, _extra=None, **_kwargs: _model_results(),
    )

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(body["images"]) == 3
    assert "装饰归属未识别，需人工复核" in body["warning"]
    assert body["detail_policy"]["confidence"] == 0.0


# 保护老数据兼容：labeler_id 为空的历史标注，第一个提交者自动认领为 owner。
def test_submit_claims_legacy_annotation_without_labeler(client, auth, users) -> None:
    client.headers.update(auth["admin"])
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


# 保护越权防护：用 A 产品的路径删 B 产品的图必须 404，不能误删。
def test_cannot_delete_an_image_through_another_product(client, auth) -> None:
    client.headers.update(auth["admin"])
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


# 保护单规则复查：只调用一条规则、rule_id 必须匹配，未知名 404。
def test_single_compliance_rule_rechecks_only_that_rule(client, auth, monkeypatch):
    client.headers.update(auth["admin"])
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
    platform: str = "shopee",
) -> tuple[str, str | None]:
    with SessionLocal() as db:
        product = Product(
            id=str(uuid4()),
            sku=f"WF-{uuid4().hex[:8]}",
            title="流程测试样衣",
            status=status,
            attributes=_workflow_attributes() if with_attributes else {},
            market_region="TH",
        )
        db.add(product)
        generation_id = None
        if generation_score is not None:
            generation = Generation(
                id=str(uuid4()),
                product_id=product.id,
                platform=platform,
                language="en",
                variant="stable",
                content=_compliant_content(),
                compliance_score=generation_score,
                content_confirmed_at=(
                    datetime.now(UTC) if status == "confirmed" else None
                ),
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


# 保护六步向导的核心业务规则（本文件最重要的用例）：
# 1) 严格顺序推进，current_step 与 blocking_reason 逐步变化；
# 2) 模板文案的预估分 96 不能当合规通过，套图/导出继续 409；
# 3) 改文案并 recheck=false 会清掉确认、退回第 5 步；
# 4) 全部完成后 6 步 completed。
def test_workflow_progression_and_step_gates(client, auth, monkeypatch) -> None:
    client.headers.update(auth["admin"])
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
    assert body["blocking_reason"] == "请先完成合规检查并处理高风险项"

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


# 保护门禁的错误语义：不存在的样衣 404、没生成文案就查/做合规 409、
# 生成套图缺内容 409，且 detail 是中文可读原因。
def test_workflow_unknown_product_and_generation_gates(client, auth) -> None:
    client.headers.update(auth["admin"])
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


# 保护“状态全派生”：不新增表/不迁移，老数据（status=annotated、score=100）
# 也能正确算出进度，draft 产品则停在第 1 步。
def test_workflow_reads_legacy_rows_without_migration(client, auth) -> None:
    annotated_id, _ = _seed_workflow_product(
        status="annotated", generation_score=100, with_images=True
    )
    body = client.get(
        f"/api/v1/products/{annotated_id}/workflow", headers=auth["admin"]
    ).json()
    assert body["current_step"] == 5
    assert body["blocking_reason"] == "请先确认对外文案"
    assert body["steps"][5]["locked"] is True

    draft_id, _ = _seed_workflow_product(
        status="draft", with_attributes=False, generation_score=100
    )
    body = client.get(
        f"/api/v1/products/{draft_id}/workflow", headers=auth["admin"]
    ).json()
    assert body["current_step"] == 1
    assert body["steps"][2]["locked"] is True
    assert body["latest_generation_id"] is not None


def _seed_versions(
    client,
    *,
    old_score: int = 100,
    latest_score: int = 94,
    latest_confirmed: bool = True,
) -> tuple[str, str, str]:
    product = _create_product(client)
    now = datetime.now(UTC)
    with SessionLocal() as db:
        stored = db.get(Product, product["id"])
        assert stored is not None
        stored.status = "confirmed"
        stored.attributes = _workflow_attributes()
        db.commit()
        old_id, latest_id = str(uuid4()), str(uuid4())
        old = Generation(
            id=old_id,
            product_id=stored.id,
            platform="shopee",
            language="en",
            variant="stable",
            content=_compliant_content("旧版标题"),
            compliance_score=old_score,
            content_confirmed_at=now - timedelta(hours=1),
            created_at=now - timedelta(hours=1),
        )
        latest = Generation(
            id=latest_id,
            product_id=stored.id,
            platform="shopee",
            language="en",
            variant="stable",
            content=_compliant_content("最新版标题"),
            compliance_score=latest_score,
            content_confirmed_at=now if latest_confirmed else None,
            created_at=now,
        )
        db.add_all([old, latest])
        db.commit()
        stored.active_generation_id = old_id
        db.commit()
    return product["id"], old_id, latest_id


# 保护 active_generation 语义：合规分与第 4/5 步跟随 active 版本切换；
# 跨产品的 generation 拒绝；置空后回退到最新一版。
def test_active_generation_drives_workflow_and_can_switch(client, auth) -> None:
    client.headers.update(auth["admin"])
    product_id, old_id, latest_id = _seed_versions(client)

    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["active_generation_id"] == old_id
    assert body["latest_generation_id"] == latest_id
    assert body["compliance_score"] == 100
    assert body["steps"][3]["completed"] is True
    assert body["steps"][4]["completed"] is True
    assert body["current_step"] == 6

    switched = client.patch(
        f"/api/v1/products/{product_id}/active-generation",
        json={"generation_id": latest_id},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["active_generation_id"] == latest_id
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["active_generation_id"] == latest_id
    assert body["latest_generation_id"] == latest_id
    assert body["compliance_score"] == 94
    assert body["current_step"] == 4
    assert body["steps"][3]["completed"] is False
    assert body["steps"][4]["locked"] is True

    switched_back = client.patch(
        f"/api/v1/products/{product_id}/active-generation",
        json={"generation_id": old_id},
    )
    assert switched_back.status_code == 200, switched_back.text
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["active_generation_id"] == old_id
    assert body["compliance_score"] == 100
    assert body["steps"][4]["completed"] is True

    other_product, other_generation = _seed_generation(compliance_score=100)
    rejected = client.patch(
        f"/api/v1/products/{product_id}/active-generation",
        json={"generation_id": other_generation},
    )
    assert rejected.status_code == 404
    assert "文案不存在" in rejected.json()["detail"]

    cleared = client.patch(
        f"/api/v1/products/{product_id}/active-generation",
        json={"generation_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["active_generation_id"] == latest_id  # 为空回退最新
    assert body["compliance_score"] == 94
    assert other_product


# 保护“只能确认当前 active 文案”：确认非 active 版本 409，切回旧版才可确认。
def test_confirm_only_accepts_the_active_generation(client, auth) -> None:
    client.headers.update(auth["admin"])
    product_id, old_id, latest_id = _seed_versions(client, latest_confirmed=False)

    rejected = client.post(f"/api/v1/generations/{latest_id}/confirm")
    assert rejected.status_code == 409
    assert "当前文案版本" in rejected.json()["detail"]

    accepted = client.post(f"/api/v1/generations/{old_id}/confirm")
    assert accepted.status_code == 200, accepted.text
    body = client.get(f"/api/v1/products/{product_id}/workflow").json()
    assert body["active_generation_id"] == old_id
    assert body["steps"][4]["completed"] is True


# 保护套图前置条件：active 文案存在通用 high 时 409 且不落任何图片；
# score<100 但只有 warn 的旧数据由闸门重新评估，不再仅凭分数阻断。
def test_image_set_requires_active_generation_no_high_compliance(client, auth) -> None:
    client.headers.update(auth["admin"])
    product_id, old_id, _ = _seed_versions(client, old_score=94, latest_score=100)

    with SessionLocal() as db:
        generation = db.get(Generation, old_id)
        assert generation is not None
        generation.content = {"title": "Seamless Bra"}
        db.commit()

    blocked = client.post(
        f"/api/v1/products/{product_id}/image-set/generate",
        json={"generation_id": old_id},
    )
    assert blocked.status_code == 409
    assert "合规" in blocked.json()["detail"]
    with SessionLocal() as db:
        assert db.query(ProductImage).filter(ProductImage.product_id == product_id).count() == 0


# 保护导出闸门：文案未“确认”时，单条 generation 导出与整个产品套图导出都 409。
def test_unconfirmed_generation_and_product_export_return_409(client, auth) -> None:
    client.headers.update(auth["admin"])
    product = _create_product(client)
    with SessionLocal() as db:
        stored = db.get(Product, product["id"])
        assert stored is not None
        stored.status = "confirmed"
        stored.attributes = _workflow_attributes()
        generation = Generation(
            id=str(uuid4()),
            product_id=stored.id,
            platform="tiktok",
            language="en",
            variant="stable",
            content={"title": "未确认标题"},
            compliance_score=100,
        )
        db.add(generation)
        db.commit()
        generation_id = generation.id

    exported = client.post(f"/api/v1/generations/{generation_id}/export")
    assert exported.status_code == 409
    assert "确认" in exported.json()["detail"]

    product_export = client.get(f"/api/v1/products/{product['id']}/images/export")
    assert product_export.status_code == 409
    assert "确认" in product_export.json()["detail"]



def _storage_snapshot() -> set[str]:
    root = Path(get_settings().storage_dir)
    return {str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()}


# 保护导出闸门：确认后文案有通用 high 仍 409 且不写任何文件；
# 旧 85 分本身不再阻断，阻断依据是重新检查后的 high 规则项。
def test_generation_export_rejects_high_risk_and_writes_nothing(client, auth) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=85
    )
    files_before = _storage_snapshot()
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.content = {"title": "Seamless Bra"}
        generation.compliance_score = 85
        db.commit()

    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 409
    assert "高风险" in response.json()["detail"]
    assert response.headers["content-type"].startswith("application/json")
    assert _storage_snapshot() == files_before


# 保护“缺快照自动补检”：确认过但合规快照缺失时，导出闸门调用同一个
# assess_compliance 落库后再放行，不再要求前端先手动点一次检查。
def test_generation_export_rechecks_missing_compliance_snapshot(client, auth) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    _set_compliant_content(generation_id)
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.compliance_score = None
        generation.compliance_checks = None
        generation.compliance_report = None
        generation.compliance_content_hash = None
        generation.compliance_checked_at = None
        db.commit()
    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        stored = db.get(Generation, generation_id)
        assert stored is not None
        assert stored.compliance_score == 100
        assert stored.compliance_report is not None
        assert stored.compliance_content_hash is not None
        assert stored.compliance_checked_at is not None


# 保护“分够但文案有高风险”：分数是 100，文案只有一个标题，闸门会补检出
# high 并 409；manifest 不能写 export_allowed:true 却仍给 ZIP。
def test_generation_export_rejects_generic_high_risk(client, auth) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.content = {"title": "Seamless Bra"}
        db.commit()
    files_before = _storage_snapshot()
    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 409
    assert "高风险" in response.json()["detail"]
    assert _storage_snapshot() == files_before


# 保护 4743 的正常路径：确认 + 100 分 + 合规文案，ZIP 的 manifest 与报告
# 都必须标 export_allowed=true，导出仍然 200。
def test_generation_export_allows_clean_100_score_with_manifest(client, auth) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    _set_compliant_content(generation_id)
    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        compliance = manifest["compliance"]
    assert compliance["score"] == 100
    assert compliance["export_allowed"] is True


def test_generation_export_allows_warn_with_warning_header_and_manifest(
    client, auth, monkeypatch
) -> None:
    """合规 2.0：通用 warn 允许导出，并在响应头与 manifest 带 warning 列表。"""
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    _set_compliant_content(generation_id)
    report = {
        "score": 96,
        "export_allowed": True,
        "counts": {"pass": 7, "warn": 1, "high": 0},
        "checks": [
            {
                "rule_id": "TEST-WARN",
                "level": "warn",
                "message": "这是一条非阻断警告",
                "suggestion": "建议人工复核",
            }
        ],
        "warnings": [
            {
                "rule_id": "TEST-WARN",
                "level": "warn",
                "message": "这是一条非阻断警告",
                "suggestion": "建议人工复核",
            }
        ],
        "rules_version": "generic-2.0-test",
        "checked_at": "2026-12-20T00:00:00+00:00",
    }
    monkeypatch.setattr("app.routes.assess_compliance", lambda generation: dict(report))
    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 200, response.text
    assert response.headers["X-Compliance-Warning-Count"] == "1"
    assert "TEST-WARN" in response.headers["X-Compliance-Warnings"]
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        compliance = json.loads(archive.read("manifest.json"))["compliance"]
    assert compliance["score"] == 96
    assert compliance["export_allowed"] is True
    assert compliance["warnings"][0]["rule_id"] == "TEST-WARN"


# 保护 P1 回归场景：标题含 Puning 时 /compliance 可能由 LLM 判 ORIGIN warn（94）；
# 这份报告必须原样贯穿 /confirm→/export，导出不能用本地 ORIGIN_HINT 把它洗成 pass。
def test_origin_warn_survives_confirm_and_export_from_saved_snapshot(
    client, auth, monkeypatch
) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=94
    )
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.content = _compliant_content("Women's High-Waist Brief — Puning")
        generation.content_confirmed_at = None
        db.commit()

    origin_check = {
        "rule_id": "ORIGIN",
        "category": "ORIGIN",
        "level": "warn",
        "message": "标题含 Puning，但详情未按目标市场写法标注原产地",
        "suggestion": "补充 Made in Puning, Guangdong, China.",
        "location": "description",
    }
    report = {
        "generation_id": generation_id,
        "score": 94,
        "export_allowed": True,
        "counts": {"pass": 7, "warn": 1, "high": 0},
        "checks": [origin_check],
        "warnings": [origin_check],
        "rules_version": "generic-2.0-test",
        "checked_at": datetime.now(UTC),
    }
    calls: list[str] = []

    def fake_assess(generation: Generation) -> dict:
        calls.append(generation.id)
        return dict(report)

    monkeypatch.setattr("app.routes.assess_compliance", fake_assess)

    checked = client.post(f"/api/v1/generations/{generation_id}/compliance")
    assert checked.status_code == 200, checked.text
    assert checked.json()["score"] == 94

    confirmed = client.post(f"/api/v1/generations/{generation_id}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    exported = client.post(f"/api/v1/generations/{generation_id}/export")
    assert exported.status_code == 200, exported.text
    # /compliance 之后 confirm 与 export 都复用保存快照，不再重新调用 assess。
    assert calls == [generation_id]
    assert exported.headers["X-Compliance-Warning-Count"] == "1"
    header_warnings = json.loads(exported.headers["X-Compliance-Warnings"])
    assert header_warnings[0]["rule_id"] == "ORIGIN"
    assert header_warnings[0]["level"] == "warn"
    with zipfile.ZipFile(BytesIO(exported.content)) as archive:
        compliance = json.loads(archive.read("manifest.json"))["compliance"]
    assert compliance["score"] == 94
    assert compliance["warnings"][0]["rule_id"] == "ORIGIN"
    with SessionLocal() as db:
        stored = db.get(Generation, generation_id)
        assert stored is not None
        assert stored.compliance_score == 94
        assert stored.compliance_report is not None
        assert stored.compliance_report["warnings"][0]["rule_id"] == "ORIGIN"


# 保护“内容变更后 stale 重新检查”：快照 hash 与当前正文不一致时，闸门必须
# 调同一个 assess_compliance 重算并落库，不能拿旧 100 分继续导出。
def test_generation_export_rechecks_stale_compliance_snapshot(client, auth) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    _set_compliant_content(generation_id)
    checked = client.post(f"/api/v1/generations/{generation_id}/compliance")
    assert checked.status_code == 200, checked.text
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        old_hash = generation.compliance_content_hash
        # 模拟迁移前旧数据/绕过 PATCH 的内容变更：版本仍带旧确认与旧快照，
        # 但正文已经不再对应报告里的 hash。
        generation.content = {"title": "Seamless Bra"}
        db.commit()

    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 409
    assert "高风险" in response.json()["detail"]
    with SessionLocal() as db:
        stored = db.get(Generation, generation_id)
        assert stored is not None
        assert stored.compliance_content_hash != old_hash
        assert any(
            item.get("level") == "high"
            for item in (stored.compliance_checks or [])
        )


# 保护“长图也走同一闸门”：高分旧快照不能给高风险文稿放行长图；
# 合规正文通过闸门后，若没有套图则返回“还没有套图”，而不是绕过闸门。
def test_long_image_uses_unified_compliance_gate(client, auth) -> None:
    client.headers.update(auth["admin"])
    product_id, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    assert generation_id is not None
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.content = {"title": "Seamless Bra"}
        db.commit()
    blocked = client.get(f"/api/v1/products/{product_id}/long-image.png")
    assert blocked.status_code == 409
    assert "高风险" in blocked.json()["detail"]

    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.content = _compliant_content()
        db.commit()
    no_images = client.get(f"/api/v1/products/{product_id}/long-image.png")
    assert no_images.status_code == 409
    assert "还没有套图" in no_images.json()["detail"]


# 保护导出请求里的 content 覆盖：它等价于改稿，旧确认不能继续放行，
# 且 409 回滚后数据库里保存的仍是被确认的旧正文。
def test_generation_export_content_override_requires_reconfirmation(client, auth) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    _set_compliant_content(generation_id)
    response = client.post(
        f"/api/v1/generations/{generation_id}/export",
        json={"content": _compliant_content("Changed title")},
    )
    assert response.status_code == 409
    assert "确认" in response.json()["detail"]
    with SessionLocal() as db:
        stored = db.get(Generation, generation_id)
        assert stored is not None
        assert stored.content["title"] == "Seamless Bra"


def test_tiktok_platform_reference_failure_does_not_block_export(
    client, auth, monkeypatch
) -> None:
    """合规 2.0：平台参考计算失败时导出仍 200，manifest 标 platform_fallback。"""
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    _set_compliant_content(generation_id)

    def boom(generation):
        raise RuntimeError("platform reference unavailable")

    monkeypatch.setattr("app.routes.evaluate_platform_rules", boom)
    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        compliance = json.loads(archive.read("manifest.json"))["compliance"]
    assert compliance["export_allowed"] is True
    assert compliance["reference_only"] is True
    assert compliance["platform_fallback"] is True
    assert "平台规则参考暂不可用" in compliance["platform_error"]


# 保护 active_generation 语义：历史版本即使 100 分也不能导出，
# 否则用户会拿到不是当前套图/当前文案的旧 ZIP。
def test_generation_export_only_allows_current_active_generation(client, auth) -> None:
    client.headers.update(auth["admin"])
    _, old_id, latest_id = _seed_versions(
        client, old_score=100, latest_score=100
    )
    _set_compliant_content(old_id)
    _set_compliant_content(latest_id)

    stale = client.post(f"/api/v1/generations/{latest_id}/export")
    assert stale.status_code == 409
    assert "当前文案版本" in stale.json()["detail"]

    current = client.post(f"/api/v1/generations/{old_id}/export")
    assert current.status_code == 200, current.text

def _platform_report(**overrides) -> dict:
    """构造最小平台报告，用于隔离测试导出硬闸门。"""
    report = {
        "platform": "tiktok",
        "platform_checks": [],
        "platform_score": 100,
        "platform_export_allowed": True,
        "platform_fallback": False,
        "rules_version": "tiktok-test",
        "rule_sources": [],
        "rules_applied": [],
        "rules_skipped": [],
        "rules_skipped_details": [],
        "rules_not_applicable": [],
        "market_region": "GLOBAL",
        "platform_skipped": 0,
        "manual_review_required": False,
        "manual_fields": [],
        "manual_review_rule_ids": [],
        "manual_review_warning": None,
        "platform_blocking_skipped": [],
    }
    report.update(overrides)
    return report


# 合规 2.0：TikTok 平台规则 warn/high 只写进参考字段，不再阻断导出。
def test_tiktok_export_platform_warn_or_high_is_reference_only(
    client, auth, monkeypatch
) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    _set_compliant_content(generation_id)
    report = _platform_report(
        platform_export_allowed=False,
        platform_checks=[
            {
                "rule_id": "TIKTOK-TITLE-FORMAT-001",
                "level": "warn",
                "message": "标题过短",
            }
        ],
        platform_score=94,
    )
    monkeypatch.setattr("app.routes.evaluate_platform_rules", lambda generation: report)
    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        compliance = json.loads(archive.read("manifest.json"))["compliance"]
    assert compliance["export_allowed"] is True
    assert compliance["reference_only"] is True
    assert compliance["platform_export_allowed"] is False
    assert compliance["platform_score"] == 94
    assert compliance["platform_checks"][0]["rule_id"] == "TIKTOK-TITLE-FORMAT-001"


# 合规 2.0：平台缺数据（可补）/未实现 skipped 只作为参考，不阻断导出。
def test_tiktok_export_platform_missing_data_is_reference_only(
    client, auth
) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    _set_compliant_content(generation_id)
    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        compliance = json.loads(archive.read("manifest.json"))["compliance"]
    assert compliance["export_allowed"] is True
    assert compliance["reference_only"] is True
    assert compliance["platform_export_allowed"] is False
    assert compliance["platform_skipped"] > 0
    assert "TIKTOK-" in json.dumps(compliance["rules_skipped_details"])


# 合规 2.0：manual-only skipped 未确认不阻断导出；确认后 manifest 仍标记已确认。
def test_tiktok_export_manual_confirmation_is_advisory(
    client, auth, monkeypatch
) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    _set_compliant_content(generation_id)
    warning = "人工复核项未自动验证：image.visual_analysis（需人工确认）。"
    report = _platform_report(
        platform_skipped=1,
        manual_review_required=True,
        manual_fields=["image.visual_analysis"],
        manual_review_rule_ids=["TIKTOK-IMAGE-005"],
        manual_review_warning=warning,
        rules_skipped=["TIKTOK-IMAGE-005"],
        rules_skipped_details=[
            {
                "rule_id": "TIKTOK-IMAGE-005",
                "reason": "missing_data",
                "missing_fields": ["image.visual_analysis"],
                "manual_fields": ["image.visual_analysis"],
                "detail": "人工未提供",
            }
        ],
    )
    monkeypatch.setattr("app.routes.evaluate_platform_rules", lambda generation: report)
    unconfirmed = client.post(f"/api/v1/generations/{generation_id}/export")
    assert unconfirmed.status_code == 200, unconfirmed.text
    assert unconfirmed.headers["X-Manual-Review-Confirmed"] == "false"
    with zipfile.ZipFile(BytesIO(unconfirmed.content)) as archive:
        unconfirmed_compliance = json.loads(archive.read("manifest.json"))[
            "compliance"
        ]
    assert unconfirmed_compliance["export_allowed"] is True
    assert unconfirmed_compliance["reference_only"] is True
    assert unconfirmed_compliance["manual_review_required"] is True
    assert unconfirmed_compliance["manual_review_confirmed"] is False

    # 人工确认（幂等 upsert）：没传 fields 时由后端从 missing_fields 补。
    confirmed = client.post(
        f"/api/v1/generations/{generation_id}/manual-reviews",
        json={"rule_id": "TIKTOK-IMAGE-005", "note": "已人工查看原图"},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["rule_id"] == "TIKTOK-IMAGE-005"
    assert body["fields"] == ["image.visual_analysis"]
    assert body["confirmed_by"] == "管理员"
    assert body["status"] == "confirmed"

    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 200, response.text
    assert response.headers["X-Compliance-Warning"] == "manual-review-required"
    assert response.headers["X-Manual-Review-Fields"] == "image.visual_analysis"
    assert response.headers["X-Manual-Review-Confirmed"] == "true"
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    compliance = manifest["compliance"]
    assert compliance["export_allowed"] is True
    assert compliance["manual_review_required"] is True
    assert compliance["manual_fields"] == ["image.visual_analysis"]
    assert compliance["manual_review_warning"] == warning
    assert compliance["manual_review_confirmed"] is True
    assert compliance["manual_reviews"][0]["rule_id"] == "TIKTOK-IMAGE-005"


# 保护 t84 正常路径：平台无 skipped 且全 pass 时，即使带人工复核 warning 也不阻断。
def test_tiktok_export_allows_clean_platform_report_without_skipped(
    client, auth, monkeypatch
) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    _set_compliant_content(generation_id)
    report = _platform_report()
    monkeypatch.setattr("app.routes.evaluate_platform_rules", lambda generation: report)
    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    compliance = manifest["compliance"]
    assert compliance["export_allowed"] is True
    assert compliance["platform_export_allowed"] is True
    assert compliance["manual_review_required"] is False
    assert "X-Compliance-Warning" not in response.headers


# 保护 init_db 幂等：重复初始化不清空既有产品数据。
def test_init_db_is_idempotent_and_preserves_existing_products(client, auth) -> None:
    client.headers.update(auth["admin"])
    from app.db import init_db

    product = _create_product(client)
    init_db()
    fetched = client.get(f"/api/v1/products/{product['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == product["id"]


# 保护生成前置：未识别不能批量生成；已有内容时导出 ZIP 要含上架说明、
# 尺码表与详情页图。
def test_batch_generation_and_export_require_previous_steps(client, auth) -> None:
    client.headers.update(auth["admin"])
    product = _create_product(client)
    batch = client.post(
        f"/api/v1/products/{product['id']}/generations/batch",
        json={"force": False},
    )
    assert batch.status_code == 409
    assert "识别" in batch.json()["detail"]

    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    _set_compliant_content(generation_id)
    exported = client.post(f"/api/v1/generations/{generation_id}/export")
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(BytesIO(exported.content)) as archive:
        names = set(archive.namelist())
        assert "upload-guide.md" in names
        assert "images/long-image.png" in names
        guide = archive.read("upload-guide.md").decode("utf-8")
        assert "Shopee" in guide
        assert "size_chart.csv" in guide
        assert "images/long-image.png" in guide


# 保护套图 ZIP 自带长图：不依赖前端先请求 /long-image.png，导出接口自己拼图并放进
# images/long-image.png；这样脚本/外部客户端直接导出也有完整素材。
def test_product_image_export_contains_long_image(client, auth) -> None:
    client.headers.update(auth["admin"])
    product_id, _ = _seed_workflow_product(
        status="confirmed", generation_score=100, with_images=True
    )
    png = _png()
    (Path(get_settings().storage_dir) / "workflow.png").write_bytes(png)

    response = client.get(f"/api/v1/products/{product_id}/images/export")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        names = set(archive.namelist())
        assert "images/long-image.png" in names
        assert archive.read("images/long-image.png").startswith(b"\x89PNG")


# 保护服务端权威：提交合规时忽略客户端伪造的 checks，服务端重算分数入库
# （伪造全 pass 也会得到 94 分）。
def test_commit_compliance_recomputes_and_ignores_forged_checks(client, auth, monkeypatch):
    client.headers.update(auth["admin"])
    from app.services.compliance_llm import RULE_SPECS, assess_compliance

    _, generation_id = _seed_generation()
    _set_compliant_content(generation_id)

    # Deterministic stand-in for the LLM: one semantic warning, seven passes.
    # 用 ORIGIN 而不是 COMPOSITION：COMPOSITION 现在由本地规则定级，LLM 不能改。
    raw = {
        "checks": [
            {
                "rule_id": item["rule_id"],
                "level": "warn" if item["rule_id"] == "ORIGIN" else "pass",
                "message": "test message",
                "suggestion": "test suggestion",
            }
            for item in RULE_SPECS
        ]
    }
    monkeypatch.setattr(
        "app.services.compliance_llm._request_llm", lambda _prompt: raw
    )

    forged = [
        {
            "rule_id": item["rule_id"],
            "category": item["category"],
            "level": "pass",
            "message": "forged pass",
            "suggestion": "forged pass",
            "location": item["location"],
        }
        for item in RULE_SPECS
    ]
    response = client.post(
        f"/api/v1/generations/{generation_id}/compliance/commit",
        json={"checks": forged},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["score"] == 94  # 100 - one warn * 6, not the forged 100
    assert body["counts"] == {"pass": 7, "warn": 1, "high": 0}
    origin = next(item for item in body["checks"] if item["rule_id"] == "ORIGIN")
    assert origin["level"] == "warn"

    with SessionLocal() as db:
        stored = db.get(Generation, generation_id)
        assert stored is not None
        assert stored.compliance_score == 94
        expected = assess_compliance(stored)

    # The committed response is the server assessor's result, not the payload.
    assert body["score"] == expected["score"]
    assert body["counts"] == expected["counts"]
    assert body["checks"] == expected["checks"]
    assert body["rules_version"] == expected["rules_version"]


# 保护平台规则接入：TikTok 响应带 platform/rules_version/rule_sources 和独立
# platform_checks；Shopee 等没有官方规则表的平台必须显式标 generic fallback。
def test_compliance_response_carries_tiktok_platform_metadata(client, auth) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_generation()
    _set_compliant_content(generation_id)

    response = client.post(f"/api/v1/generations/{generation_id}/compliance")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["platform"] == "tiktok"
    assert body["platform_fallback"] is False
    assert body["rules_version"].startswith("tiktok-")
    assert body["engine_version"]
    assert body["platform_checks"]
    assert body["rule_sources"]
    assert body["rules_applied"]
    assert all(item["source_url"] for item in body["platform_checks"])
    assert all(item["platform"] == "tiktok" for item in body["platform_checks"])
    # 通用 8 条仍是原形状：platform 字段只在 platform_checks 里。
    assert len(body["checks"]) == 8
    assert all("platform" not in item for item in body["checks"])

    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.platform = "shopee"
        db.commit()

    fallback = client.post(f"/api/v1/generations/{generation_id}/compliance")
    assert fallback.status_code == 200, fallback.text
    fallback_body = fallback.json()
    assert fallback_body["platform"] == "shopee"
    assert fallback_body["platform_fallback"] is True
    assert fallback_body["platform_checks"] == []
    assert fallback_body["rules_version"].startswith("generic-")
    assert len(fallback_body["rules_applied"]) == 8


# 保护平台单条重查：TIKTOK-* 不在通用 RULE_SPECS，也必须能按 id 返回。
def test_platform_single_rule_recheck(client, auth) -> None:
    client.headers.update(auth["admin"])
    _, generation_id = _seed_generation()
    _set_compliant_content(generation_id)

    response = client.post(
        f"/api/v1/generations/{generation_id}/compliance/TIKTOK-COMPOSITION-001"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rule_id"] == "TIKTOK-COMPOSITION-001"
    assert body["platform"] == "tiktok"
    assert body["source_url"].startswith("https://")


# 保护修正建议接口：返回 rule_id/文案/model，且走产品上下文生成。
def test_compliance_fix_suggestion_uses_product_context(client, auth, monkeypatch):
    client.headers.update(auth["admin"])
    _, generation_id = _seed_generation()
    monkeypatch.setattr(
        "app.routes.suggest_compliance_fix",
        lambda *args, **kwargs: {
            "text": "中国广东普宁制造。",
            "fabric": "",
            "care": "",
            "model": "test-model",
            "mock": False,
        },
    )
    response = client.post(
        f"/api/v1/generations/{generation_id}/compliance/ORIGIN/suggest",
        json={"message": "未写原产地", "suggestion": "补充原产地"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rule_id"] == "ORIGIN"
    assert body["text"] == "中国广东普宁制造。"
    assert body["model"] == "test-model"


# 保护单规则提交：复用已存检查结果，只重跑这一条，不全量重算。
def test_commit_single_rule_reuses_stored_checks(client, auth, monkeypatch):
    client.headers.update(auth["admin"])
    from app.services.compliance_llm import RULE_SPECS

    _, generation_id = _seed_generation()
    _set_compliant_content(generation_id)
    raw = {
        "checks": [
            {
                "rule_id": item["rule_id"],
                "level": "warn" if item["rule_id"] == "ORIGIN" else "pass",
                "message": "test message",
                "suggestion": "test suggestion",
            }
            for item in RULE_SPECS
        ]
    }
    monkeypatch.setattr(
        "app.services.compliance_llm._request_llm", lambda _prompt: raw
    )
    first = client.post(
        f"/api/v1/generations/{generation_id}/compliance/commit", json={"checks": []}
    )
    assert first.status_code == 200, first.text
    assert first.json()["score"] == 94

    monkeypatch.setattr(
        "app.routes.assess_single",
        lambda _generation, _rule_id: {
            "rule_id": "ORIGIN",
            "category": "原产地/认证",
            "level": "pass",
            "message": "已标注原产地",
            "suggestion": "保持",
            "location": "description",
        },
    )
    monkeypatch.setattr(
        "app.routes.assess_compliance",
        lambda _generation: (_ for _ in ()).throw(AssertionError("full check called")),
    )
    single = client.post(
        f"/api/v1/generations/{generation_id}/compliance/commit",
        json={"checks": [], "rule_id": "ORIGIN"},
    )
    assert single.status_code == 200, single.text
    body = single.json()
    assert body["score"] == 100
    assert next(
        item for item in body["checks"] if item["rule_id"] == "ORIGIN"
    )["level"] == "pass"


# 保护“改文案即失效确认”：提交时带 content 会写入内容并清空 content_confirmed_at。
def test_commit_applies_content_edit_and_clears_confirmation(client, auth, monkeypatch):
    client.headers.update(auth["admin"])
    _, generation_id = _seed_generation(compliance_score=100)
    edited = {"title": "Edited seamless bra", "description": "Edited copy"}

    monkeypatch.setattr("app.routes.assess_compliance", _passing_compliance)
    response = client.post(
        f"/api/v1/generations/{generation_id}/compliance/commit",
        json={"checks": [], "content": edited},
    )
    assert response.status_code == 200, response.text
    assert response.json()["score"] == 100

    with SessionLocal() as db:
        stored = db.get(Generation, generation_id)
        assert stored is not None
        assert stored.content == edited
        assert stored.content_confirmed_at is None
        assert stored.compliance_score == 100


# 保护 recheck=false 语义：不清旧分但清确认；之后再 commit 必须重新评估，
# 不能沿用旧的 100 分。
def test_content_edit_with_recheck_false_clears_confirmation(client, auth, monkeypatch):
    client.headers.update(auth["admin"])
    _, generation_id = _seed_generation(compliance_score=100)

    response = client.patch(
        f"/api/v1/generations/{generation_id}/content?recheck=false",
        json={"content": {"title": "Changed without recheck"}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["content_confirmed_at"] is None

    with SessionLocal() as db:
        stored = db.get(Generation, generation_id)
        assert stored is not None
        assert stored.content_confirmed_at is None

    # A later commit must not inherit the old score; it re-assesses the edit.
    monkeypatch.setattr(
        "app.routes.assess_compliance",
        lambda _generation: {**_passing_compliance(_generation), "score": 73},
    )
    committed = client.post(
        f"/api/v1/generations/{generation_id}/compliance/commit",
        json={"checks": []},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["score"] == 73


# --------------------------------------------------------------- write auth


_CONTENT_WRITE_CASES = [
    ("post", "/api/v1/uploads", {"files": {"file": ("main.png", _png(), "image/png")}}),
    (
        "post",
        "/api/v1/products",
        {"json": {"sku": "AUTH-MATRIX", "title": "鉴权矩阵样衣"}},
    ),
    (
        "post",
        "/api/v1/products/missing/images",
        {"files": {"file": ("main.png", _png(), "image/png")}},
    ),
    ("delete", "/api/v1/products/missing/images/missing", {}),
    (
        "post",
        "/api/v1/products/missing/image-set/generate",
        {"json": {"generation_id": None}},
    ),
    ("patch", "/api/v1/products/missing/images/order", {"json": {"image_ids": []}}),
    (
        "patch",
        "/api/v1/products/missing/active-generation",
        {"json": {"generation_id": None}},
    ),
    (
        "patch",
        "/api/v1/products/missing/attributes",
        {"json": {"key": "category", "value": "文胸"}},
    ),
    (
        "patch",
        "/api/v1/products/missing/size-chart",
        {"json": {"rows": [{"size": "75B", "underbust": "70", "bust": "85"}]}},
    ),
    ("post", "/api/v1/products/missing/confirm", {}),
    ("delete", "/api/v1/products/missing", {}),
    ("post", "/api/v1/products/missing/recognize", {}),
    (
        "post",
        "/api/v1/products/missing/generate",
        {"json": {"platform": "tiktok", "language": "zh", "variant": "stable"}},
    ),
    (
        "post",
        "/api/v1/products/missing/generations/batch",
        {"json": {"force": False}},
    ),
    (
        "patch",
        "/api/v1/generations/missing/content",
        {"json": {"content": {"title": "修改"}}},
    ),
    ("post", "/api/v1/generations/missing/confirm", {}),
    ("post", "/api/v1/generations/missing/compliance", {}),
    (
        "post",
        "/api/v1/generations/missing/compliance/commit",
        {"json": {"checks": []}},
    ),
    ("post", "/api/v1/generations/missing/export", {}),
]


# 保护写接口登录闸门（参数化矩阵覆盖约 20 个端点）：未登录一律 401“请先登录”。
@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    _CONTENT_WRITE_CASES,
    ids=[f"{method} {path}" for method, path, _ in _CONTENT_WRITE_CASES],
)
def test_content_write_endpoints_require_login(client, method, path, kwargs) -> None:
    response = client.request(method, path, **kwargs)
    assert response.status_code == 401, response.text
    assert response.json()["detail"] == "请先登录"


# 保护复核员只读：内容写接口对 reviewer 一律 403“没有权限执行此操作”。
@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    _CONTENT_WRITE_CASES,
    ids=[f"{method} {path}" for method, path, _ in _CONTENT_WRITE_CASES],
)
def test_reviewer_cannot_write_content(client, auth, method, path, kwargs) -> None:
    response = client.request(method, path, headers=auth["reviewer"], **kwargs)
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "没有权限执行此操作"


# 保护内部角色可用性：admin 与 labeler 都能建样衣，初始状态 draft。
def test_admin_and_labeler_can_create_products(client, auth) -> None:
    for role in ("admin", "labeler"):
        response = client.post(
            "/api/v1/products",
            json={"sku": f"AUTH-{role}-{uuid4().hex[:8]}", "title": f"{role} 样衣"},
            headers=auth[role],
        )
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "draft"


# 保护读接口不被写权限误伤：复核员仍能读 workflow。
def test_reviewer_can_still_read_content(client, auth) -> None:
    product = _create_product(client, headers=auth["admin"])
    response = client.get(
        f"/api/v1/products/{product['id']}/workflow", headers=auth["reviewer"]
    )
    assert response.status_code == 200, response.text
    assert response.json()["steps"]


# 保护女裤 AI 模特契约：不再 400/隐藏入口，而是走“腰胯到大腿中部”三角度；
# 三张文件名与顺序保持不变，前端不用为品类换一套渲染逻辑。
def test_model_image_supports_women_panty_lower_body(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id = _create_women_panty(client, title="高腰直筒女裤")
    _add_upload_image(product_id, _png(color="white"))
    seen: dict[str, object] = {}

    def fake_generate(source, extra=None, *, garment_type="bra", **_kwargs):
        seen.update(source=source, extra=extra, garment_type=garment_type)
        return _model_results(shots=MODEL_SHOTS_LOWER)

    monkeypatch.setattr("app.routes.generate_model_images", fake_generate)
    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert [image["filename"] for image in body["images"]] == [
        "ai-model-front.png",
        "ai-model-angle35.png",
        "ai-model-angle65.png",
    ]
    assert "腰胯" in body["warning"] and "人工复核" in body["warning"]
    assert seen["garment_type"] == "women_panty"
    for image in body["images"]:
        path = Path(get_settings().storage_dir) / image["image_url"].removeprefix("/media/")
        with Image.open(path) as opened:
            assert opened.size == (1152, 1536)


# 高腰/侧拼款：AI 三图必须降级成“氛围图”。t47 原型证明 prompt 只能把结构
# 拉回一半（腰头仍会低于肚脐），所以路由要主动开结构条款 + 追加 warning，
# 不能让前端把这种图当主图/规格图使用。
def test_model_image_marks_high_waist_panty_as_mood_only(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id = _create_women_panty(client, title="高腰收腹侧拼女裤")
    _add_upload_image(product_id, _png(color="white"))
    seen: dict[str, object] = {}

    def fake_generate(source, extra=None, *, structure=False, **_kwargs):
        seen.update(structure=structure)
        return _model_results(shots=MODEL_SHOTS_LOWER)

    monkeypatch.setattr("app.routes.generate_model_images", fake_generate)
    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )

    assert response.status_code == 201, response.text
    assert seen["structure"] is True
    warning = response.json()["warning"]
    assert "仅作氛围图" in warning
    assert "腰头高度" in warning


def test_model_image_keeps_default_prompt_for_low_waist_panty(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    """低腰款不该被结构条款改版式：structure=False，warning 也不加降级话术。"""
    client.headers.update(auth["admin"])
    product_id = _create_women_panty(client, title="低腰蕾丝女裤")
    _add_upload_image(product_id, _png(color="white"))
    seen: dict[str, object] = {}

    def fake_generate(source, extra=None, *, structure=False, **_kwargs):
        seen.update(structure=structure)
        return _model_results(shots=MODEL_SHOTS_LOWER)

    monkeypatch.setattr("app.routes.generate_model_images", fake_generate)
    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )

    assert response.status_code == 201, response.text
    assert seen["structure"] is False
    assert "仅作氛围图" not in response.json()["warning"]


# AI 多图编辑：真实商品图 + 已有正面底图 → 一张 ai-model-edit；高腰款也允许。
def test_edit_model_image_persists_one_shot(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth["admin"])
    product_id = _create_women_panty(client, title="高腰侧拼女裤")
    _add_upload_image(product_id, _png((1200, 1200), color="white"))
    _add_model_image(product_id)
    seen: dict[str, object] = {}

    def fake_edit(source: bytes, base: bytes, garment_type: str, prompt=None) -> bytes:
        seen.update(source=source, base=base, garment_type=garment_type)
        return _png((768, 1024), color="pink")

    monkeypatch.setattr("app.routes.edit_model_image", fake_edit)
    response = client.post(
        f"/api/v1/products/{product_id}/model-image/edit", json={}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["image"]["filename"] == "ai-model-edit.png"
    assert body["image"]["kind"] == "model"
    assert body["image"]["source"] == "ai"
    assert "多图编辑" in body["warning"] and "人工复核" in body["warning"]
    assert seen["source"] and seen["base"]
    assert seen["garment_type"] == "women_panty"


def test_edit_model_image_rejects_bra(client, auth) -> None:
    client.headers.update(auth["admin"])
    product = _create_product(client)
    _add_upload_image(product["id"], _png())
    _add_model_image(product["id"])
    response = client.post(
        f"/api/v1/products/{product['id']}/model-image/edit", json={}
    )
    assert response.status_code == 400
    assert "只支持裤装" in response.json()["detail"]


def test_product_region_fields_and_uploaded_image_dimensions_roundtrip(client, auth) -> None:
    """t76：市场/价格/品牌数据可落库，上传图片写入真实宽高并回读。"""
    client.headers.update(auth["admin"])
    created = client.post(
        "/api/v1/products",
        json={
            "sku": f"REGION-{uuid4().hex[:8]}",
            "title": "泰国市场男裤",
            "garment_type": "men_panty",
            "market_region": "TH",
            "brand": "UTO",
            "brand_authorized": True,
            "brand_authorization_document": "/media/auth.pdf",
            "price": 199.0,
            "sale_price": 159.0,
            "shipping_fee": 0.0,
            "tax": 7.0,
            "currency": "THB",
            "certifications": [{"type": "OEKO-TEX"}],
            "ocr_text": "UTO",
            "visual_analysis": {"is_front_view": True},
        },
    )
    assert created.status_code == 201, created.text
    product = created.json()
    assert product["market_region"] == "TH"
    assert product["brand"] == "UTO"
    assert product["brand_authorized"] is True
    assert product["price"] == 199.0
    assert product["currency"] == "THB"
    assert product["certifications"] == [{"type": "OEKO-TEX"}]
    assert product["ocr_text"] == "UTO"
    assert product["visual_analysis"] == {"is_front_view": True}

    uploaded = client.post(
        f"/api/v1/products/{product['id']}/images",
        files={"file": ("main.png", _png((20, 30)), "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    image = uploaded.json()
    assert image["width_px"] == 1200
    assert image["height_px"] == 1200
    assert image["width"] == 1200
    assert image["height"] == 1200
    assert image.get("original_url", "").startswith("/media/sets/")

    with SessionLocal() as db:
        stored = db.get(ProductImage, image["id"])
        assert stored is not None
        assert stored.width_px == 1200
        assert stored.height_px == 1200


def test_compliance_exposes_region_and_skipped_details(client, auth) -> None:
    """t76：响应带 market_region/rules_skipped_details；缺宽高时明确 skipped。"""
    client.headers.update(auth["admin"])
    product_id, generation_id = _seed_generation()
    _set_compliant_content(generation_id)
    with SessionLocal() as db:
        product = db.get(Product, product_id)
        assert product is not None
        product.market_region = "TH"
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.market_region = "TH"
        db.commit()

    response = client.post(f"/api/v1/generations/{generation_id}/compliance")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["market_region"] == "TH"
    assert body["rules_not_applicable"]
    assert body["rules_skipped_details"]
    assert any(
        item["rule_id"] == "TIKTOK-IMAGE-001" and item["missing_fields"]
        for item in body["rules_skipped_details"]
    )
    assert "TIKTOK-COMPOSITION-003" in body["rules_not_applicable"]


def test_seller_profile_create_patch_roundtrip(client, auth) -> None:
    """t88：卖家联系信息/原产地/价格历史/活动字段经 API 创建、PATCH、回读。"""
    client.headers.update(auth["admin"])
    created = client.post(
        "/api/v1/products",
        json={
            "sku": f"SELLER-{uuid4().hex[:8]}",
            "title": "卖家资料测试款",
            "garment_type": "women_panty",
            "market_region": "TH",
            "contact_name": "卖家陈",
            "contact_phone": "+66 2 000 0000",
            "contact_email": "seller@example.com",
            "contact_address": "Bangkok 10110, Thailand",
            "response_time": "24 hours",
            "origin_country": "China",
            "imported_goods": "Yes",
            "price": 299,
            "currency": "THB",
            "market_reference_price": 250,
            "price_history": [{"date": "2026-11-01", "price": 299}],
            "activity_record": {"activity": "11.11", "price": 199},
        },
    )
    assert created.status_code == 201, created.text
    product = created.json()
    assert product["contact_name"] == "卖家陈"
    assert product["contact_email"] == "seller@example.com"
    assert product["origin_country"] == "China"
    assert product["imported_goods"] == "Yes"
    assert product["price_history"] == [{"date": "2026-11-01", "price": 299}]
    assert product["activity_record"] == {"activity": "11.11", "price": 199}

    patched = client.patch(
        f"/api/v1/products/{product['id']}",
        json={
            "contact_email": "after-sales@example.com",
            "response_time": "12 hours",
            "origin_country": "Vietnam",
            "imported_goods": "No",
            "market_reference_price": 260,
        },
    )
    assert patched.status_code == 200, patched.text
    updated = patched.json()
    assert updated["contact_email"] == "after-sales@example.com"
    assert updated["response_time"] == "12 hours"
    assert updated["origin_country"] == "Vietnam"
    assert updated["imported_goods"] == "No"
    assert updated["market_reference_price"] == 260
    # 未提交的字段保持不变（局部更新）
    assert updated["contact_name"] == "卖家陈"


def test_listing_export_contains_seller_profile_and_missing_placeholders(
    client, auth, monkeypatch
) -> None:
    """t88：ZIP 的 listing.md/txt 输出卖家联系/原产地/价格；空值写“未提供”。"""
    client.headers.update(auth["admin"])
    product_id, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    assert generation_id is not None
    _set_compliant_content(generation_id)
    patched = client.patch(
        f"/api/v1/products/{product_id}",
        json={
            "contact_name": "卖家陈",
            "contact_phone": "+66 2 000 0000",
            "contact_email": "seller@example.com",
            "contact_address": "Bangkok 10110, Thailand",
            "response_time": "24 hours",
            "origin_country": "China",
            "imported_goods": "Yes",
            "price": 299,
            "currency": "THB",
            "market_reference_price": 250,
            "price_history": [{"date": "2026-11-01", "price": 299}],
            "activity_record": {"activity": "11.11", "price": 199},
        },
    )
    assert patched.status_code == 200, patched.text
    monkeypatch.setattr(
        "app.routes.evaluate_platform_rules",
        lambda generation: _platform_report(
            platform_export_allowed=True, market_region="TH"
        ),
    )
    response = client.post(f"/api/v1/generations/{generation_id}/export")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(BytesIO(response.content)) as archive:
        markdown = archive.read("listing.md").decode("utf-8")
        text = archive.read("listing.txt").decode("utf-8")
    assert "## Seller contact" in markdown
    assert "- Contact person: 卖家陈" in markdown
    assert "- Email: seller@example.com" in markdown
    assert "- Response time: 24 hours" in markdown
    assert "- Origin country: China" in markdown
    assert "- Imported goods: Yes" in markdown
    assert "- Tax: 未提供" in markdown
    assert "Activity record:" in markdown and "11.11" in markdown
    assert "Seller contact:" in text
    assert "Email: seller@example.com" in text
    assert "Origin & pricing:" in text
    assert "Tax: 未提供" in text


def test_tiktok_global_region_is_reference_only(client, auth) -> None:
    """合规 2.0：TikTok 未选市场时平台参考报错，但不阻断通用合规/导出。"""
    client.headers.update(auth["admin"])
    product_id, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    assert generation_id is not None
    _set_compliant_content(generation_id)
    with SessionLocal() as db:
        product = db.get(Product, product_id)
        assert product is not None
        product.market_region = "GLOBAL"
        db.commit()

    response = client.post(f"/api/v1/generations/{generation_id}/compliance")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["market_region"] == "GLOBAL"
    assert body["market_region_required"] is True
    assert "market_region" in body["platform_error"]
    assert body["platform_checks"] == []
    assert body["platform_export_allowed"] is False
    assert body["export_allowed"] is True
    assert body["reference_only"] is True

    exported = client.post(f"/api/v1/generations/{generation_id}/export")
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(BytesIO(exported.content)) as archive:
        compliance = json.loads(archive.read("manifest.json"))["compliance"]
    assert compliance["export_allowed"] is True
    assert compliance["reference_only"] is True
    assert "market_region" in compliance["platform_error"]


def test_tiktok_manual_review_partial_and_blocking_skipped(
    client, auth, monkeypatch
) -> None:
    """合规 2.0：部分确认/blocking skipped 只影响平台参考，不影响通用导出。"""
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    _set_compliant_content(generation_id)
    report = _platform_report(
        platform_skipped=2,
        manual_review_required=True,
        manual_fields=["image.visual_analysis", "product.attributes.brand"],
        manual_review_rule_ids=["TIKTOK-IMAGE-005", "TIKTOK-IP-002"],
        manual_review_warning="需人工确认",
        rules_skipped=["TIKTOK-IMAGE-005", "TIKTOK-IP-002"],
        rules_skipped_details=[
            {
                "rule_id": "TIKTOK-IMAGE-005",
                "reason": "missing_data",
                "missing_fields": ["image.visual_analysis"],
                "manual_fields": ["image.visual_analysis"],
                "detail": "人工未提供",
            },
            {
                "rule_id": "TIKTOK-IP-002",
                "reason": "missing_data",
                "missing_fields": ["product.attributes.brand"],
                "manual_fields": ["product.attributes.brand"],
                "detail": "人工未提供",
            },
        ],
    )
    monkeypatch.setattr("app.routes.evaluate_platform_rules", lambda generation: report)

    first = client.post(
        f"/api/v1/generations/{generation_id}/manual-reviews",
        json={"rule_id": "TIKTOK-IMAGE-005"},
    )
    assert first.status_code == 200, first.text
    partial = client.post(f"/api/v1/generations/{generation_id}/export")
    assert partial.status_code == 200, partial.text
    with zipfile.ZipFile(BytesIO(partial.content)) as archive:
        partial_compliance = json.loads(archive.read("manifest.json"))["compliance"]
    assert partial_compliance["export_allowed"] is True
    assert partial_compliance["reference_only"] is True
    assert partial_compliance["manual_review_confirmed"] is False
    assert partial_compliance["manual_review_pending_rule_ids"] == [
        "TIKTOK-IP-002"
    ]

    # 幂等 upsert：同一 rule_id 再确认只更新原记录，GET 仍只有一条。
    again = client.post(
        f"/api/v1/generations/{generation_id}/manual-reviews",
        json={
            "rule_id": "TIKTOK-IMAGE-005",
            "fields": ["image.visual_analysis", "image.ocr_text"],
            "note": "复核完成",
        },
    )
    assert again.status_code == 200, again.text
    assert again.json()["fields"] == ["image.visual_analysis", "image.ocr_text"]
    listed = client.get(f"/api/v1/generations/{generation_id}/manual-reviews")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["note"] == "复核完成"

    # 确认第二条后放行；换成 blocking skipped 仍必须 409。
    second = client.post(
        f"/api/v1/generations/{generation_id}/manual-reviews",
        json={"rule_id": "TIKTOK-IP-002"},
    )
    assert second.status_code == 200, second.text
    assert client.post(f"/api/v1/generations/{generation_id}/export").status_code == 200

    blocking_report = _platform_report(
        platform_skipped=2,
        platform_export_allowed=False,
        manual_review_required=True,
        manual_fields=["image.visual_analysis"],
        manual_review_rule_ids=["TIKTOK-IMAGE-005"],
        manual_review_warning="需人工确认",
        rules_skipped=["TIKTOK-IMAGE-005", "TIKTOK-IMAGE-001"],
        rules_skipped_details=[
            report["rules_skipped_details"][0],
            {
                "rule_id": "TIKTOK-IMAGE-001",
                "reason": "missing_data",
                "missing_fields": ["image.width", "image.height"],
                "manual_fields": [],
                "detail": "缺少必需数据",
            },
        ],
        platform_blocking_skipped=["TIKTOK-IMAGE-001"],
    )
    monkeypatch.setattr(
        "app.routes.evaluate_platform_rules", lambda generation: blocking_report
    )
    still_blocked = client.post(f"/api/v1/generations/{generation_id}/export")
    assert still_blocked.status_code == 200, still_blocked.text
    with zipfile.ZipFile(BytesIO(still_blocked.content)) as archive:
        compliance = json.loads(archive.read("manifest.json"))["compliance"]
    assert compliance["export_allowed"] is True
    assert compliance["reference_only"] is True
    assert compliance["platform_export_allowed"] is False
    assert compliance["platform_blocking_skipped"] == ["TIKTOK-IMAGE-001"]


def test_tiktok_manual_review_roles_and_invalid_rule(client, auth, monkeypatch) -> None:
    """reviewer/labeler 可确认；缺失的 blocking 规则不能被人工确认绕过。"""
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    _set_compliant_content(generation_id)
    report = _platform_report(
        platform_skipped=1,
        platform_export_allowed=False,
        manual_review_required=True,
        manual_fields=["image.visual_analysis"],
        manual_review_rule_ids=["TIKTOK-IMAGE-005"],
        manual_review_warning="需人工确认",
        rules_skipped=["TIKTOK-IMAGE-005", "TIKTOK-IMAGE-001"],
        rules_skipped_details=[
            {
                "rule_id": "TIKTOK-IMAGE-005",
                "reason": "missing_data",
                "missing_fields": ["image.visual_analysis"],
                "manual_fields": ["image.visual_analysis"],
                "detail": "人工未提供",
            },
            {
                "rule_id": "TIKTOK-IMAGE-001",
                "reason": "missing_data",
                "missing_fields": ["image.width"],
                "manual_fields": [],
                "detail": "缺少必需数据",
            },
        ],
        platform_blocking_skipped=["TIKTOK-IMAGE-001"],
    )
    monkeypatch.setattr("app.routes.evaluate_platform_rules", lambda generation: report)

    reviewer = client.post(
        f"/api/v1/generations/{generation_id}/manual-reviews",
        json={"rule_id": "TIKTOK-IMAGE-005"},
        headers=auth["reviewer"],
    )
    assert reviewer.status_code == 200, reviewer.text
    labeler = client.post(
        f"/api/v1/generations/{generation_id}/manual-reviews",
        json={"rule_id": "TIKTOK-IMAGE-005", "note": "labeler 确认"},
        headers=auth["labeler"],
    )
    assert labeler.status_code == 200, labeler.text
    assert labeler.json()["confirmed_by"] == "标注员"

    bypass = client.post(
        f"/api/v1/generations/{generation_id}/manual-reviews",
        json={"rule_id": "TIKTOK-IMAGE-001"},
        headers=auth["admin"],
    )
    assert bypass.status_code == 409, bypass.text
    assert "不是可人工确认" in bypass.json()["detail"]


def test_tiktok_manual_review_revoke_reject_and_reconfirm(
    client, auth, monkeypatch
) -> None:
    """t93 + 合规 2.0：撤销/驳回只改变平台参考确认状态，不阻断通用导出。"""
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="tiktok"
    )
    _set_compliant_content(generation_id)
    report = _platform_report(
        platform_skipped=1,
        manual_review_required=True,
        manual_fields=["image.visual_analysis"],
        manual_review_rule_ids=["TIKTOK-IMAGE-005"],
        manual_review_warning="人工复核项未自动验证：image.visual_analysis。",
        rules_skipped=["TIKTOK-IMAGE-005"],
        rules_skipped_details=[
            {
                "rule_id": "TIKTOK-IMAGE-005",
                "reason": "missing_data",
                "missing_fields": ["image.visual_analysis"],
                "manual_fields": ["image.visual_analysis"],
                "detail": "人工未提供",
            }
        ],
    )
    monkeypatch.setattr("app.routes.evaluate_platform_rules", lambda generation: report)
    base = f"/api/v1/generations/{generation_id}"

    # 没有确认记录时不能凭空撤销/驳回。
    missing = client.post(f"{base}/manual-reviews/TIKTOK-IMAGE-005/revoke")
    assert missing.status_code == 404, missing.text

    confirmed = client.post(
        f"{base}/manual-reviews", json={"rule_id": "TIKTOK-IMAGE-005"}
    )
    assert confirmed.status_code == 200, confirmed.text
    assert client.post(f"{base}/export").status_code == 200

    revoked = client.post(
        f"{base}/manual-reviews/TIKTOK-IMAGE-005/revoke",
        json={"review_note": "复核发现图片缺失"},
        headers=auth["reviewer"],
    )
    assert revoked.status_code == 200, revoked.text
    body = revoked.json()
    assert body["status"] == "revoked"
    assert body["revoked_by"] == "复核员"
    assert body["revoked_at"]
    assert body["review_note"] == "复核发现图片缺失"

    revoked_export = client.post(f"{base}/export")
    assert revoked_export.status_code == 200, revoked_export.text
    assert revoked_export.headers["X-Manual-Review-Confirmed"] == "false"
    with zipfile.ZipFile(BytesIO(revoked_export.content)) as archive:
        revoked_compliance = json.loads(archive.read("manifest.json"))["compliance"]
    assert revoked_compliance["export_allowed"] is True
    assert revoked_compliance["manual_review_confirmed"] is False
    assert revoked_compliance["manual_reviews"] == []

    # 重复撤销幂等：状态不变，不刷新审计时间/备注。
    again = client.post(
        f"{base}/manual-reviews/TIKTOK-IMAGE-005/revoke",
        json={"review_note": "重复调用不应覆盖"},
    )
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "revoked"
    assert again.json()["revoked_at"] == body["revoked_at"]
    assert again.json()["review_note"] == "复核发现图片缺失"

    reconfirmed = client.post(
        f"{base}/manual-reviews",
        json={"rule_id": "TIKTOK-IMAGE-005", "note": "已补充信息，再次确认"},
    )
    assert reconfirmed.status_code == 200, reconfirmed.text
    assert reconfirmed.json()["status"] == "confirmed"
    assert reconfirmed.json()["confirmed_by"] == "管理员"
    assert reconfirmed.json()["revoked_by"] == "复核员"
    exported = client.post(f"{base}/export")
    assert exported.status_code == 200, exported.text
    assert exported.headers["X-Manual-Review-Confirmed"] == "true"
    with zipfile.ZipFile(BytesIO(exported.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    compliance = manifest["compliance"]
    assert compliance["manual_review_confirmed"] is True
    assert compliance["manual_reviews"][0]["status"] == "confirmed"
    assert compliance["manual_reviews"][0]["revoked_by"] == "复核员"

    rejected = client.post(
        f"{base}/manual-reviews/TIKTOK-IMAGE-005/reject",
        json={"note": "驳回：图片仍不可见"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["revoked_by"] == "管理员"
    assert rejected.json()["review_note"] == "驳回：图片仍不可见"
    rejected_export = client.post(f"{base}/export")
    assert rejected_export.status_code == 200, rejected_export.text
    assert rejected_export.headers["X-Manual-Review-Confirmed"] == "false"

    # 重复驳回幂等，再次确认仍可覆盖 rejected。
    rejected_again = client.post(
        f"{base}/manual-reviews/TIKTOK-IMAGE-005/reject",
        headers=auth["labeler"],
    )
    assert rejected_again.status_code == 200, rejected_again.text
    assert rejected_again.json()["status"] == "rejected"
    assert rejected_again.json()["revoked_by"] == "管理员"
    final = client.post(
        f"{base}/manual-reviews", json={"rule_id": "TIKTOK-IMAGE-005"}
    )
    assert final.status_code == 200, final.text
    assert final.json()["status"] == "confirmed"
    assert client.post(f"{base}/export").status_code == 200

    listed = client.get(f"{base}/manual-reviews")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["status"] == "confirmed"


def test_manual_review_revoke_reject_non_tiktok_unchanged(client, auth) -> None:
    """非 TikTok：不要求人工确认，也不能通过对它调用撤销/驳回产生副作用。"""
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100, platform="shopee"
    )
    _set_compliant_content(generation_id)
    assert client.get(f"/api/v1/generations/{generation_id}/manual-reviews").json() == []
    revoked = client.post(
        f"/api/v1/generations/{generation_id}/manual-reviews/TIKTOK-IMAGE-005/revoke"
    )
    assert revoked.status_code == 409, revoked.text
    rejected = client.post(
        f"/api/v1/generations/{generation_id}/manual-reviews/TIKTOK-IMAGE-005/reject"
    )
    assert rejected.status_code == 409, rejected.text


# ==================== t113 P0-1：上传规范化图 → 识别路径 / fail-closed ====================


def _upload_normalized_product(client, color=(16, 32, 64)) -> dict:
    """上传一张纯色图并创建商品，返回商品 JSON；image_url 指向 /media/normalized/。"""
    upload = client.post(
        "/api/v1/uploads",
        files={"file": ("normalized.png", _png((32, 32), color), "image/png")},
    )
    assert upload.status_code == 200, upload.text
    assert upload.json()["url"].startswith("/media/normalized/")
    created = client.post(
        "/api/v1/products",
        json={
            "sku": f"NRM-{uuid4().hex[:8]}",
            "title": "识别路径测试",
            "image_url": upload.json()["url"],
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def _qwen_test_settings():
    """用真实 storage_dir、但强制 qwen 模式，避免测试真连外网。"""
    base = get_settings()
    return type(
        "QwenSettings",
        (),
        {
            "vision_mode": "qwen",
            "dashscope_api_key": "test-key",
            "qwen_vl_base_url": "https://example.invalid",
            "qwen_vl_model": "qwen3-vl-plus",
            "vision_timeout_seconds": 2,
            "storage_dir": base.storage_dir,
        },
    )()


def test_upload_normalized_image_then_recognize_reads_normalized_pixels(
    client, auth, monkeypatch
) -> None:
    """P0-1：识别必须读到 /media/normalized/<uuid>.jpg 的像素，而不是回退 mock。"""
    client.headers.update(auth["admin"])
    product = _upload_normalized_product(client)

    captured: dict[str, str] = {}

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"items": _mock_result("/")["items"]}, ensure_ascii=False
                            )
                        }
                    }
                ]
            }

    def fake_post(url, headers, json, timeout):
        captured["data_url"] = json["messages"][1]["content"][0]["image_url"]["url"]
        return Response()

    monkeypatch.setattr(recognition, "get_settings", lambda: _qwen_test_settings())
    monkeypatch.setattr(recognition.httpx, "post", fake_post)
    monkeypatch.setattr(routes, "run_auto_evidence_for_product", lambda *a, **k: None)

    response = client.post(f"/api/v1/products/{product['id']}/recognize")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "recognized"
    assert body["attributes"]["mock"] is False

    data_url = captured["data_url"]
    assert data_url.startswith("data:image/jpeg;base64,")
    decoded = Image.open(
        BytesIO(base64.b64decode(data_url.split(",", 1)[1]))
    ).convert("RGB")
    pixel = decoded.getpixel((decoded.width // 2, decoded.height // 2))
    assert all(abs(pixel[i] - expected) <= 16 for i, expected in enumerate((16, 32, 64)))


def test_recognize_qwen_failure_returns_502_and_keeps_status(client, auth, monkeypatch) -> None:
    """P0-1：qwen 模式失败必须 502，不写 attributes、不把 draft 改成 recognized。"""
    client.headers.update(auth["admin"])
    product = _upload_normalized_product(client)

    monkeypatch.setattr(recognition, "get_settings", lambda: _qwen_test_settings())

    def fail_post(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(recognition.httpx, "post", fail_post)
    monkeypatch.setattr(routes, "run_auto_evidence_for_product", lambda *a, **k: None)

    response = client.post(f"/api/v1/products/{product['id']}/recognize")
    assert response.status_code == 502, response.text
    assert "识别失败" in response.json()["detail"]

    with SessionLocal() as db:
        stored = db.get(Product, product["id"])
        assert stored is not None
        assert stored.status == "draft"
        assert stored.attributes == {}


def test_mock_recognition_cannot_be_confirmed_without_demo_switch(
    client, auth, monkeypatch
) -> None:
    """mock 结果默认不可确认；只有显式 ALLOW_MOCK_CONFIRM 演示开关才放行。"""
    client.headers.update(auth["admin"])
    product = _upload_normalized_product(client)
    monkeypatch.setattr(routes, "run_auto_evidence_for_product", lambda *a, **k: None)

    recognized = client.post(f"/api/v1/products/{product['id']}/recognize")
    assert recognized.status_code == 200, recognized.text
    assert recognized.json()["attributes"]["mock"] is True

    monkeypatch.setattr(
        routes, "settings", routes.settings.model_copy(update={"allow_mock_confirm": False})
    )
    blocked = client.post(f"/api/v1/products/{product['id']}/confirm")
    assert blocked.status_code == 409, blocked.text
    assert "演示识别" in blocked.json()["detail"]

    monkeypatch.setattr(
        routes, "settings", routes.settings.model_copy(update={"allow_mock_confirm": True})
    )
    for key in recognized.json()["attributes"]["items"]:
        patched = client.patch(
            f"/api/v1/products/{product['id']}/attributes",
            json={"key": key, "confirm": True},
        )
        assert patched.status_code == 200, patched.text
    allowed = client.post(f"/api/v1/products/{product['id']}/confirm")
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "confirmed"


# ==================== t115：合规一致性 / 统一就绪闸门 ====================
def test_content_edit_invalidates_compliance_and_manual_reviews(
    client, auth, monkeypatch: pytest.MonkeyPatch
) -> None:
    """改稿后旧分/旧 checks/旧人工确认全部失效；recheck=false 仍要重算。"""
    client.headers.update(auth["admin"])
    _product_id, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    with SessionLocal() as db:
        db.add(
            ComplianceManualReview(
                id=str(uuid4()),
                generation_id=generation_id,
                rule_id="TIKTOK-ORIGIN-003",
                fields=["product.origin_country"],
                confirmed_by="Admin",
                status="confirmed",
                confirmed_at=datetime.now(UTC),
            )
        )
        generation = db.get(Generation, generation_id)
        assert generation is not None
        old_content = dict(generation.content)
        db.commit()

    def fake_assess(generation: Generation) -> dict:
        return {
            "generation_id": generation.id,
            "score": 80,
            "export_allowed": False,
            "checks": [{"rule_id": "X", "level": "high", "message": "changed"}],
        }

    monkeypatch.setattr(routes, "assess_compliance", fake_assess)
    response = client.patch(
        f"/api/v1/generations/{generation_id}/content?recheck=false",
        json={"content": {"title": "Changed title"}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["content"]["title"] == "Changed title"
    assert body["content_confirmed_at"] is None
    assert body["compliance_score"] == 80
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        assert generation.compliance_checks == [
            {"rule_id": "X", "level": "high", "message": "changed"}
        ]
        review = db.query(ComplianceManualReview).filter_by(
            generation_id=generation_id
        ).one()
        assert review.status == "revoked"
        assert review.revoked_by == "system:content-changed"
        assert review.revoked_at is not None
    # 旧确认失效后导出必须 409，且不再沿用旧 100 分。
    blocked = client.post(f"/api/v1/generations/{generation_id}/export")
    assert blocked.status_code == 409, blocked.text
    assert old_content != body["content"]


def test_product_fact_change_stales_generation_and_blocks_export(
    client, auth
) -> None:
    """改属性/尺码后旧文案 stale：导出与确认都 409，不允许旧文案配新尺码。"""
    client.headers.update(auth["admin"])
    product_id, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    _set_compliant_content(generation_id)

    changed = client.patch(
        f"/api/v1/products/{product_id}/attributes",
        json={"key": "category", "value": "蕾丝文胸"},
    )
    assert changed.status_code == 200, changed.text

    exported = client.post(f"/api/v1/generations/{generation_id}/export")
    assert exported.status_code == 409, exported.text
    assert "失效" in exported.json()["detail"] or "stale" in exported.json()["detail"]

    confirmed = client.post(f"/api/v1/generations/{generation_id}/confirm")
    assert confirmed.status_code == 409, confirmed.text
    assert "失效" in confirmed.json()["detail"] or "stale" in confirmed.json()["detail"]

    # 尺码表也是商品事实：重新生成/确认前一样不能导出旧套图。
    product_id2, generation_id2 = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    _set_compliant_content(generation_id2)
    resized = client.patch(
        f"/api/v1/products/{product_id2}/size-chart",
        json={
            "rows": [
                {"size": "M", "underbust": "73-77", "bust": "83-87"},
            ]
        },
    )
    assert resized.status_code == 200, resized.text
    image_export = client.get(f"/api/v1/products/{product_id2}/images/export")
    assert image_export.status_code == 409, image_export.text
    assert "失效" in image_export.json()["detail"] or "stale" in image_export.json()["detail"]


def test_confirm_generation_blocks_high_compliance(client, auth) -> None:
    """确认是最终签字，不能绕过第 4 步：通用 high 时 409。"""
    client.headers.update(auth["admin"])
    _, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=96
    )
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.content = {"title": "Seamless Bra"}
        db.commit()
    response = client.post(f"/api/v1/generations/{generation_id}/confirm")
    assert response.status_code == 409, response.text
    assert "合规" in response.json()["detail"]


def test_model_image_gate_blocks_high_compliance_checks(
    client, auth
) -> None:
    """模特图与套图/导出共用闸门：通用 high 必须阻断；warn 由其他用例覆盖。"""
    client.headers.update(auth["admin"])
    product_id, generation_id = _seed_workflow_product(
        status="confirmed", generation_score=100
    )
    with SessionLocal() as db:
        generation = db.get(Generation, generation_id)
        assert generation is not None
        generation.content = {"title": "Seamless Bra"}
        db.commit()

    response = client.post(
        f"/api/v1/products/{product_id}/model-image/generate", json={}
    )
    assert response.status_code == 409, response.text
    assert "合规" in response.json()["detail"]


def test_list_products_default_returns_52_and_respects_limit(client, auth) -> None:
    """t158：默认上限 200，52 条样衣不能被截断；limit 夹在 1..500。"""
    created_ids: set[str] = set()
    for index in range(52):
        response = client.post(
            "/api/v1/products",
            json={"sku": f"LIST-{index}-{uuid4().hex[:6]}", "title": f"分页样衣{index}"},
            headers=auth["admin"],
        )
        assert response.status_code == 201, response.text
        created_ids.add(response.json()["id"])

    response = client.get("/api/v1/products", headers=auth["admin"])
    assert response.status_code == 200, response.text
    listed = response.json()
    assert isinstance(listed, list)
    assert len(listed) == 52
    assert created_ids.issubset({item["id"] for item in listed})

    # limit 下限 1，上限 500：批量补到 502 条后，超过 500 的 limit 只能取 500。
    with SessionLocal() as db:
        db.add_all(
            [
                Product(
                    id=str(uuid4()),
                    sku=f"BULK-{index}-{uuid4().hex[:6]}",
                    title=f"批量样衣{index}",
                    attributes={},
                    dataset_type="workflow",
                )
                for index in range(450)
            ]
        )
        db.commit()

    one = client.get("/api/v1/products?limit=1", headers=auth["admin"])
    assert one.status_code == 200
    assert len(one.json()) == 1
    capped = client.get("/api/v1/products?limit=9999", headers=auth["admin"])
    assert capped.status_code == 200
    assert len(capped.json()) == 500


def test_annotation_queue_returns_over_200_with_limit_500(client, auth) -> None:
    """t158：标注队列默认 200、上限 500，205 条标注样衣用 limit=500 可全取。"""
    with SessionLocal() as db:
        products = [
            Product(
                id=str(uuid4()),
                sku=f"QUEUE-{index}-{uuid4().hex[:6]}",
                title=f"队列样衣{index}",
                attributes={},
                dataset_type="annotation",
                status="draft",
            )
            for index in range(205)
        ]
        db.add_all(products)
        db.flush()
        db.add_all(
            [
                Annotation(
                    id=str(uuid4()),
                    product_id=product.id,
                    labels={},
                    status="draft",
                    labeler="队列标注员",
                )
                for product in products
            ]
        )
        db.commit()

    response = client.get(
        "/api/v1/annotations/queue?limit=500", headers=auth["admin"]
    )
    assert response.status_code == 200, response.text
    assert len(response.json()) == 205
    default = client.get("/api/v1/annotations/queue", headers=auth["admin"])
    assert default.status_code == 200
    assert len(default.json()) == 200


def test_annotation_material_sum_and_review_history(client, auth) -> None:
    """成分合计必须接近 100%；复核历史只增不减，通过后 review_note 清空。"""
    client.headers.update(auth["admin"])
    product = _create_product(client)
    product_id = product["id"]

    bad = client.put(
        f"/api/v1/annotations/{product_id}",
        json={"labels": _labels(material_composition="棉95%/氨纶95%")},
        headers=auth["labeler"],
    )
    assert bad.status_code == 422, bad.text
    assert "百分比合计" in bad.json()["detail"]

    good_labels = _labels(material_composition="棉95%/氨纶5%")
    assert (
        client.put(
            f"/api/v1/annotations/{product_id}",
            json={"labels": good_labels},
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/annotations/{product_id}/submit",
            json={"labels": good_labels},
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    rejected = client.post(
        f"/api/v1/annotations/{product_id}/review",
        json={"decision": "rejected", "note": "成分说明再确认"},
        headers=auth["reviewer"],
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["review_note"] == "成分说明再确认"
    assert rejected.json()["review_history"][-1]["decision"] == "rejected"

    assert (
        client.post(
            f"/api/v1/annotations/{product_id}/submit",
            json={"labels": good_labels},
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    approved = client.post(
        f"/api/v1/annotations/{product_id}/review",
        json={"decision": "reviewed", "note": "复核通过"},
        headers=auth["reviewer"],
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["review_note"] is None
    assert [item["decision"] for item in body["review_history"]] == [
        "rejected",
        "reviewed",
    ]
    assert body["review_history"][-1]["note"] == "复核通过"
