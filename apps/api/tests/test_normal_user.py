"""Normal-user self-registration and owner-scoped sample records."""

from __future__ import annotations

from uuid import uuid4


def _register(client, username: str) -> dict:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "display_name": "普宁测试工厂",
            "password": "factory123",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_register_creates_normal_user_and_logs_in(client):
    username = f"factory_{uuid4().hex[:8]}"
    body = _register(client, username)
    assert body["user"]["role"] == "user"
    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["username"] == username


def test_duplicate_username_is_rejected(client):
    username = f"factory_{uuid4().hex[:8]}"
    _register(client, username)
    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "display_name": "另一个工厂",
            "password": "factory123",
        },
    )
    assert response.status_code == 409


def test_normal_user_can_run_own_flow_but_cannot_annotate(client, auth):
    username = f"factory_{uuid4().hex[:8]}"
    body = _register(client, username)
    user_header = {"Authorization": f"Bearer {body['access_token']}"}
    user_id = body["user"]["id"]

    own = client.post(
        "/api/v1/products",
        json={"title": "普通用户的样衣"},
        headers=user_header,
    )
    assert own.status_code == 201, own.text
    assert own.json()["owner_id"] == user_id

    other = client.post(
        "/api/v1/products",
        json={"title": "标注员创建的样衣"},
        headers=auth["labeler"],
    )
    assert other.status_code == 201, other.text

    listed = client.get("/api/v1/products", headers=user_header)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [own.json()["id"]]

    hidden = client.get(f"/api/v1/products/{other.json()['id']}", headers=user_header)
    assert hidden.status_code == 404

    recognized = client.post(
        f"/api/v1/products/{own.json()['id']}/recognize",
        headers=user_header,
    )
    assert recognized.status_code == 200, recognized.text

    fixed = client.patch(
        f"/api/v1/products/{own.json()['id']}/attributes",
        json={"key": "strap", "confirm": True},
        headers=user_header,
    )
    assert fixed.status_code == 200, fixed.text

    confirmed = client.post(
        f"/api/v1/products/{own.json()['id']}/confirm",
        headers=user_header,
    )
    assert confirmed.status_code == 200, confirmed.text

    generated = client.post(
        f"/api/v1/products/{own.json()['id']}/generate",
        json={"platform": "tiktok", "language": "en", "variant": "stable"},
        headers=user_header,
    )
    assert generated.status_code == 201, generated.text

    hidden_generate = client.post(
        f"/api/v1/products/{other.json()['id']}/generate",
        json={"platform": "tiktok", "language": "en", "variant": "stable"},
        headers=user_header,
    )
    assert hidden_generate.status_code == 404

    annotation = client.put(
        f"/api/v1/annotations/{own.json()['id']}",
        json={"labels": {}},
        headers=user_header,
    )
    assert annotation.status_code == 403

    # Admins and labelers still see both records.
    all_rows = client.get("/api/v1/products", headers=auth["admin"])
    assert all_rows.status_code == 200
    assert len(all_rows.json()) == 2
