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

