"""P1 安全修复测试：媒体路径 containment、远程 URL 白名单、生产默认密钥 fail-closed、标注 RBAC。

中文导读
- 媒体：只允许 storage 根下的 /media 相对路径；绝对路径/../NUL/符号链接越界全部 None。
- 远程 URL：默认禁用；只有 ALLOWED_IMAGE_HOSTS 中 host 才放行。
- 生产配置：APP_ENV=production 且使用默认 JWT 密钥/admin 密码时，Settings 直接 ValueError。
- 标注：普通 user 无权限；labeler 仅本人/未标注；reviewer 仅 submitted/reviewed；
  reviewer 的 rejected 队列必须为空，submit 只允许 labeler/admin。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.config import (
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_AUTH_SECRET_KEY,
    Settings,
)
from app.db import SessionLocal
from app.models import Annotation, Product


def _use_storage(monkeypatch, root: Path, hosts: str = "") -> None:
    monkeypatch.setattr(
        "app.services.media.get_settings",
        lambda: SimpleNamespace(storage_dir=str(root), allowed_image_hosts=hosts),
    )


def test_media_resolver_rejects_absolute_traversal_nul_and_symlink_escape(
    tmp_path, monkeypatch
) -> None:
    from app.services.media import resolve_media_path

    root = tmp_path / "storage"
    (root / "normalized").mkdir(parents=True)
    inside = root / "normalized" / "ok.jpg"
    inside.write_bytes(b"ok")
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    (root / "link.jpg").symlink_to(outside)
    _use_storage(monkeypatch, root)

    assert resolve_media_path("/media/normalized/ok.jpg") == inside.resolve()
    # 绝对路径即使正好在 storage 内也不接受（防止调用方把任意系统路径塞进来）。
    assert resolve_media_path(str(inside)) is None
    assert resolve_media_path("/media/../secret.txt") is None
    assert resolve_media_path("../secret.txt") is None
    assert resolve_media_path("/media//etc/passwd") is None
    assert resolve_media_path("/media/normalized/ok.jpg\x00") is None
    assert resolve_media_path("/media/link.jpg") is None
    assert resolve_media_path("https://example.com/a.jpg") is None
    assert resolve_media_path("/media/normalized/missing.jpg") is None
    assert resolve_media_path("") is None


def test_remote_image_whitelist_defaults_off_and_matches_exact_host(
    tmp_path, monkeypatch
) -> None:
    from app.services.media import is_remote_image_allowed

    _use_storage(monkeypatch, tmp_path)
    assert is_remote_image_allowed("https://cdn.example.com/a.jpg") is False
    assert is_remote_image_allowed(None) is False

    _use_storage(monkeypatch, tmp_path, "cdn.example.com, images.example.org")
    assert is_remote_image_allowed("https://cdn.example.com/a.jpg") is True
    assert is_remote_image_allowed("http://images.example.org/x.png") is True
    assert is_remote_image_allowed("https://cdn.example.com.evil.com/a.jpg") is False
    assert is_remote_image_allowed("https://evil.com/cdn.example.com/a.jpg") is False
    assert is_remote_image_allowed("ftp://cdn.example.com/a.jpg") is False


def test_recognition_remote_url_is_rejected_before_http_call(monkeypatch) -> None:
    from app.services import recognition

    def should_not_call(*args, **kwargs):
        raise AssertionError("未授权远程 URL 不应发起请求")

    monkeypatch.setattr(recognition.httpx, "get", should_not_call)
    monkeypatch.setattr(
        "app.services.media.get_settings",
        lambda: SimpleNamespace(storage_dir="/tmp", allowed_image_hosts=""),
    )
    with pytest.raises(recognition.RecognitionError, match="远程图片地址未授权"):
        recognition._image_to_data_url("https://evil.example/x.jpg")


def test_production_settings_fail_closed_on_default_secrets(monkeypatch) -> None:
    with pytest.raises(ValidationError, match="AUTH_SECRET_KEY"):
        Settings(
            app_env="production",
            auth_secret_key=DEFAULT_AUTH_SECRET_KEY,
            admin_password="strong-password-123",
        )
    with pytest.raises(ValidationError, match="ADMIN_PASSWORD"):
        Settings(
            app_env="production",
            auth_secret_key="x" * 48,
            admin_password=DEFAULT_ADMIN_PASSWORD,
        )
    # 生产环境显式覆盖后允许；开发环境仍可用默认值离线启动。
    assert (
        Settings(
            app_env="production",
            auth_secret_key="x" * 48,
            admin_password="strong-password-123",
        ).app_env
        == "production"
    )
    assert (
        Settings(
            app_env="development",
            auth_secret_key=DEFAULT_AUTH_SECRET_KEY,
            admin_password=DEFAULT_ADMIN_PASSWORD,
        ).app_env
        == "development"
    )


def test_production_startup_import_fails_with_default_secrets() -> None:
    env = os.environ.copy()
    env.update(
        {
            "APP_ENV": "production",
            "AUTH_SECRET_KEY": DEFAULT_AUTH_SECRET_KEY,
            "ADMIN_PASSWORD": DEFAULT_ADMIN_PASSWORD,
        }
    )
    api_dir = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-c", "from app.main import app"],
        cwd=api_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0
    assert "AUTH_SECRET_KEY" in result.stderr + result.stdout


def _register_normal(client) -> dict[str, str]:
    username = f"secuser_{uuid4().hex[:8]}"
    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "display_name": "安全测试用户",
            "password": "factory123",
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _annotation_product(client, headers) -> str:
    response = client.post(
        "/api/v1/products",
        json={
            "sku": f"SEC-{uuid4().hex[:8]}",
            "title": "标注权限测试",
            "dataset_type": "annotation",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_annotation_rbac_blocks_normal_user_reviewer_submit_and_rejected_leak(
    client, auth
) -> None:
    # 用合法词条：本用例只验证 RBAC/状态机，不应依赖“任意值都能保存”的旧行为。
    labels = {
        "labels": {
            "category": "文胸",
            "cup": "3/4 杯",
            "strap": "固定",
            "lace": "蕾丝",
            "fabric": "锦纶/氨纶",
            "craft": "无感标签",
            "style": "通勤",
            "selling_points": "透气",
        }
    }
    normal = _register_normal(client)

    submitted_id = _annotation_product(client, auth["admin"])
    rejected_id = _annotation_product(client, auth["admin"])
    draft_id = _annotation_product(client, auth["admin"])

    assert (
        client.put(
            f"/api/v1/annotations/{submitted_id}", json=labels, headers=auth["labeler"]
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/annotations/{submitted_id}/submit",
            json=labels,
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/v1/annotations/{rejected_id}", json=labels, headers=auth["labeler"]
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/annotations/{rejected_id}/submit",
            json=labels,
            headers=auth["labeler"],
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/annotations/{rejected_id}/review",
            json={"decision": "rejected", "note": "补材质"},
            headers=auth["reviewer"],
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/v1/annotations/{draft_id}", json=labels, headers=auth["labeler"]
        ).status_code
        == 200
    )

    # 普通 user（非 admin/labeler/reviewer）不能读标注统计/队列/详情。
    for path in (
        "/api/v1/annotations/stats",
        "/api/v1/annotations/queue?status=all",
        f"/api/v1/annotations/{submitted_id}",
    ):
        assert client.get(path, headers=normal).status_code == 403, path

    # 复核员看不到草稿；能看 submitted；rejected 自己的队列必须为空。
    assert (
        client.get(
            f"/api/v1/annotations/{draft_id}", headers=auth["reviewer"]
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/annotations/{submitted_id}", headers=auth["reviewer"]
        ).status_code
        == 200
    )
    rejected_queue = client.get(
        "/api/v1/annotations/queue?status=rejected", headers=auth["reviewer"]
    )
    assert rejected_queue.status_code == 200
    assert rejected_queue.json() == []
    submitted_queue = client.get(
        "/api/v1/annotations/queue?status=submitted", headers=auth["reviewer"]
    )
    assert submitted_queue.status_code == 200
    assert {item["product"]["id"] for item in submitted_queue.json()} == {submitted_id}

    # 提交只允许 labeler/admin，复核员不能代提交。
    assert (
        client.post(
            f"/api/v1/annotations/{draft_id}/submit",
            json=labels,
            headers=auth["reviewer"],
        ).status_code
        == 403
    )
    # 管理员仍可查看草稿。
    assert (
        client.get(f"/api/v1/annotations/{draft_id}", headers=auth["admin"]).status_code
        == 200
    )

    # 确认测试数据确实写入（避免测试仅因数据不存在而通过）。
    with SessionLocal() as db:
        assert db.get(Product, submitted_id) is not None
        assert (
            db.query(Annotation)
            .filter(Annotation.product_id == submitted_id)
            .one_or_none()
            is not None
        )
