"""Normal-user self-registration and owner-scoped sample records.
中文导读
--------
普通用户（role=user）自助注册与“只看自己的样衣”的权限边界：
注册即登录、重名 409、他人样衣 404、能走识别/确认/生成、标注 403。
fixture 用 ``_register`` 现注册两个普通用户 + conftest 的 ``auth``（管理员）做对照。
"""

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


# 保护自助注册：默认角色 user、注册即登录（cookie + token 都能取到 /auth/me）。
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


# 保护用户名唯一：重名注册返回 409，而不是 500 或静默覆盖。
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


# 保护普通用户的权限边界：只能看到/操作自己的样衣（他人 404），
# 能走识别→确认→生成，但不能进标注（403）。这是六步向导对 C 端开放的信任边界。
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
