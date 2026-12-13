"""Regression tests for batch Chinese originals and safe zh replacement.
中文导读
--------
本项目“生成外语文案时同步生成中文原版”的回归测试：批量每平台只有 1 条 zh、
重复生成不重复、已确认的旧版保留、未确认的旧版被替换。
fixture 走 ``_seed_product`` / ``_seed_zh`` 直接造产品与 generation 行，
断言落在数据库行数与 ``content_confirmed_at`` 上，避免只测接口表象。
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from app.db import SessionLocal
from app.models import Generation, Product

PLATFORMS = ("tiktok", "shopee", "lazada")
LABELS = {
    "category": "文胸",
    "cup": "无钢圈",
    "strap": "固定",
    "lace": "光面",
    "fabric": "锦纶/氨纶",
    "craft": "果冻条",
    "style": "通勤",
    "selling_points": "舒适",
}


def _attributes() -> dict:
    return {
        "items": {
            key: {
                "value": value,
                "confidence": 1.0,
                "evidence": "人工确认",
                "source": "human",
            }
            for key, value in LABELS.items()
        },
        "overall_confidence": 1.0,
    }


def _seed_product() -> str:
    with SessionLocal() as db:
        product = Product(
            id=str(uuid4()),
            sku=f"ZH-{uuid4().hex[:8]}",
            title="中文原版测试样衣",
            status="confirmed",
            attributes=_attributes(),
        )
        db.add(product)
        db.commit()
        return product.id


def _seed_zh(
    product_id: str,
    platform: str,
    *,
    confirmed: bool,
    suffix: str = "",
) -> str:
    with SessionLocal() as db:
        generation = Generation(
            id=str(uuid4()),
            product_id=product_id,
            platform=platform,
            language="zh",
            variant="stable",
            content={"title": f"旧中文原版{suffix}"},
            original_content={"title": f"旧中文原版{suffix}"},
            content_confirmed_at=datetime.now(UTC) if confirmed else None,
        )
        db.add(generation)
        db.commit()
        return generation.id


def _zh_rows(product_id: str, platform: str) -> list[Generation]:
    with SessionLocal() as db:
        return (
            db.query(Generation)
            .filter(
                Generation.product_id == product_id,
                Generation.platform == platform,
                Generation.language == "zh",
                Generation.variant == "stable",
            )
            .order_by(Generation.created_at.asc(), Generation.id.asc())
            .all()
        )


# 保护批量生成口径：3 平台 × 4 语言 = 12 条，每个平台的中文原版只有 1 条；
# 强制重跑也不重复。为什么：中文原版是外语版的来源，重复会让“改中文→刷新外语”失效。
def test_batch_generates_one_chinese_original_per_platform(client, auth) -> None:
    product_id = _seed_product()

    response = client.post(
        f"/api/v1/products/{product_id}/generations/batch",
        json={"force": False},
        headers=auth["admin"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["errors"] == []
    assert len(body["items"]) == 12

    for platform in PLATFORMS:
        languages = [
            item["language"] for item in body["items"] if item["platform"] == platform
        ]
        assert sorted(languages) == ["en", "id", "th", "zh"]
        assert len(_zh_rows(product_id, platform)) == 1

    # Re-running the batch must not leave a second unconfirmed zh snapshot.
    again = client.post(
        f"/api/v1/products/{product_id}/generations/batch",
        json={"force": True},
        headers=auth["admin"],
    )
    assert again.status_code == 200, again.text
    assert again.json()["errors"] == []
    for platform in PLATFORMS:
        assert len(_zh_rows(product_id, platform)) == 1


# 保护单条重复生成：同一平台再点一次不会多出中文原版，且新生成默认未确认。
def test_repeated_single_generation_does_not_duplicate_zh(client, auth) -> None:
    product_id = _seed_product()
    payload = {"platform": "tiktok", "language": "en", "variant": "stable"}

    first = client.post(
        f"/api/v1/products/{product_id}/generate",
        json=payload,
        headers=auth["admin"],
    )
    assert first.status_code == 201, first.text
    second = client.post(
        f"/api/v1/products/{product_id}/generate",
        json=payload,
        headers=auth["admin"],
    )
    assert second.status_code == 201, second.text

    rows = _zh_rows(product_id, "tiktok")
    assert len(rows) == 1
    assert rows[0].content_confirmed_at is None


# 保护已确认的旧中文原版：重新生成外语时不能覆盖用户已经确认过的中文文案。
# fixture：_seed_zh() 预置一条 content_confirmed_at 非空的 zh 行。
def test_confirmed_old_zh_is_preserved(client, auth) -> None:
    product_id = _seed_product()
    old_id = _seed_zh(product_id, "tiktok", confirmed=True)

    response = client.post(
        f"/api/v1/products/{product_id}/generate",
        json={"platform": "tiktok", "language": "en", "variant": "stable"},
        headers=auth["admin"],
    )
    assert response.status_code == 201, response.text

    rows = _zh_rows(product_id, "tiktok")
    by_id = {row.id: row for row in rows}
    assert old_id in by_id
    assert by_id[old_id].content_confirmed_at is not None
    assert len(rows) == 2
    assert any(row.content_confirmed_at is None for row in rows)


# 保护未确认旧版的替换：未确认的中文原版应被新内容替换，只留 1 条，避免历史垃圾堆积。
def test_unconfirmed_old_zh_is_replaced(client, auth) -> None:
    product_id = _seed_product()
    first_old = _seed_zh(product_id, "tiktok", confirmed=False, suffix="一")
    second_old = _seed_zh(product_id, "tiktok", confirmed=False, suffix="二")

    response = client.post(
        f"/api/v1/products/{product_id}/generate",
        json={"platform": "tiktok", "language": "en", "variant": "stable"},
        headers=auth["admin"],
    )
    assert response.status_code == 201, response.text

    rows = _zh_rows(product_id, "tiktok")
    ids = {row.id for row in rows}
    assert first_old not in ids
    assert second_old not in ids
    assert len(rows) == 1
    assert rows[0].content_confirmed_at is None
