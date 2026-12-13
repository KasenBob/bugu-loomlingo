"""中文导读
--------
账号安全的最小契约：密码只存哈希、JWT 带 sub/role。这两条塌了，后面所有鉴权都无意义。
"""

import jwt

from app.auth import create_access_token, hash_password, verify_password
from app.config import get_settings
from app.models import User


def _user() -> User:
    return User(
        id="u-test",
        username="tester",
        display_name="测试员",
        password_hash="x",
        role="reviewer",
        is_active=True,
    )


# 保护密码存储契约：库里只存 bcrypt 哈希，verify 能对上原密码、拒绝错密码。
# 为什么必须有：登录、改密、建账号全走这两个函数，哈希失效等于所有账号失守。
def test_password_hash_roundtrip() -> None:
    hashed = hash_password("secret123")
    assert hashed != "secret123"
    assert verify_password("secret123", hashed)
    assert not verify_password("wrong", hashed)


# 保护 JWT 载荷契约：sub=用户 id、role=角色。
# 为什么必须有：接口鉴权只读这两个字段，少一个就会把所有人当匿名或错角色。
def test_access_token_carries_subject_and_role() -> None:
    token = create_access_token(_user())
    payload = jwt.decode(
        token,
        get_settings().auth_secret_key,
        algorithms=["HS256"],
    )
    assert payload["sub"] == "u-test"
    assert payload["role"] == "reviewer"
    assert payload["username"] == "tester"
