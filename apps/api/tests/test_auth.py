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


def test_password_hash_roundtrip() -> None:
    hashed = hash_password("secret123")
    assert hashed != "secret123"
    assert verify_password("secret123", hashed)
    assert not verify_password("wrong", hashed)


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
