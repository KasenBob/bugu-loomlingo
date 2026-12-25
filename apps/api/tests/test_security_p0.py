"""P0 安全回归：匿名不可读商品/翻译，KG 导出不落公开目录。"""


def _product(client, auth):
    response = client.post(
        "/api/v1/products",
        headers=auth["admin"],
        json={"title": "P0 安全测试"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_anonymous_product_reads_require_login(client, auth) -> None:
    product_id = _product(client, auth)
    paths = [
        "/api/v1/products",
        f"/api/v1/products/{product_id}",
        f"/api/v1/products/{product_id}/images",
        f"/api/v1/products/{product_id}/workflow",
        f"/api/v1/products/{product_id}/generations",
        f"/api/v1/products/{product_id}/long-image.png",
        f"/api/v1/products/{product_id}/images/export",
    ]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 401, (path, response.status_code, response.text)


def test_translate_requires_login(client, auth) -> None:
    payload = {"text": "无钢圈文胸", "target_language": "zh"}
    assert client.post("/api/v1/translate", json=payload).status_code == 401
    assert (
        client.post(
            "/api/v1/translate/batch",
            json={"texts": ["无钢圈", "透气"], "target_language": "zh"},
        ).status_code
        == 401
    )
    assert (
        client.post("/api/v1/translate", json=payload, headers=auth["admin"]).status_code
        == 200
    )


def test_translate_batch_rejects_oversized_item(client, auth) -> None:
    response = client.post(
        "/api/v1/translate/batch",
        json={"texts": ["a" * 3001], "target_language": "zh"},
        headers=auth["admin"],
    )
    assert response.status_code == 422
    assert "3000" in response.text



def test_media_requires_login_and_cookie_is_usable(client, users) -> None:
    """媒体直链必须登录；HTTP 演示下 Cookie 不能带 Secure。"""
    from app.config import get_settings

    settings = get_settings()
    path = settings.storage_dir
    from pathlib import Path

    media = Path(path) / "p0-media.txt"
    media.write_text("private image placeholder", encoding="utf-8")
    try:
        assert client.get("/media/p0-media.txt").status_code == 401
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "secret123"},
        )
        assert login.status_code == 200
        assert "secure" not in login.headers.get("set-cookie", "").lower()
        assert client.get("/media/p0-media.txt").status_code == 200
    finally:
        media.unlink(missing_ok=True)


def test_labeler_cannot_see_seller_contact_fields(client, auth) -> None:
    response = client.post(
        "/api/v1/products",
        headers=auth["admin"],
        json={
            "title": "P0 联系人脱敏测试",
            "contact_name": "卖家甲",
            "contact_phone": "13800000000",
            "contact_email": "seller@example.com",
            "contact_address": "普宁某街道",
        },
    )
    assert response.status_code == 201, response.text
    product_id = response.json()["id"]
    admin_view = client.get(f"/api/v1/products/{product_id}", headers=auth["admin"]).json()
    assert admin_view["contact_phone"] == "13800000000"
    for role in ("labeler", "reviewer"):
        view = client.get(
            f"/api/v1/products/{product_id}", headers=auth[role]
        ).json()
        assert view["contact_name"] is None
        assert view["contact_phone"] is None
        assert view["contact_email"] is None
        assert view["contact_address"] is None
