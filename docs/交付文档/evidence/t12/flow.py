"""t12 集成验收：通过 HTTP 跑通主流程，逐步记录状态码，失败不中断。"""
from __future__ import annotations

import json
import mimetypes
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE = "http://127.0.0.1:18000/api/v1"
OUT = Path("/tmp/bugu-int")
IMG = Path("/Users/kasenbob/Documents/DSH/Workplace/布谷织译/assets/test_picture/IMG_4647.jpeg")
result: dict[str, dict] = {}


def call(method: str, path: str, token: str | None = None, payload=None,
         file: Path | None = None, raw: bool = False, timeout: int = 240):
    url = BASE + path
    headers = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if file is not None:
        boundary = uuid.uuid4().hex
        body = b""
        body += f"--{boundary}\r\n".encode()
        body += f'Content-Disposition: form-data; name="file"; filename="{file.name}"\r\n'.encode()
        body += f"Content-Type: {mimetypes.guess_type(file.name)[0] or 'application/octet-stream'}\r\n\r\n".encode()
        body += file.read_bytes() + b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        data = body
    elif payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, body, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)
    except Exception as exc:  # noqa: BLE001 - integration probe keeps going
        return 0, str(exc).encode(), {}


def step(name: str, status: int, body: bytes, note: str = "", expect=(200, 201)):
    ok = status in expect
    text = body[:600].decode("utf-8", "replace") if not body.startswith(b"PK\x03\x04") else f"<zip {len(body)} bytes>"
    result[name] = {"status": status, "ok": ok, "note": note, "body": text}
    print(f"[{'OK' if ok else 'FAIL'}] {name}: HTTP {status} {note} {text[:300]}")


def token_of(name: str) -> str:
    return result[name]["token"]


# 1) 登录 admin（空库由生产启动初始化）
st, body, _ = call("POST", "/auth/login", payload={"username": "admin", "password": "Integration-2026"})
step("login_admin", st, body)
admin_token = json.loads(body)["access_token"]

# 2) 管理员建账号（系统没有公开注册，注册=管理员建用户），再分别登录
for role, name in (("labeler", "labeler1"), ("reviewer", "reviewer1")):
    st, body, _ = call("POST", "/users", admin_token,
                       {"username": name, "display_name": name, "password": "Passw0rd-2026", "role": role})
    step(f"create_user_{name}", st, body)
    st, body, _ = call("POST", "/auth/login", payload={"username": name, "password": "Passw0rd-2026"})
    step(f"login_{name}", st, body)
    if st == 200:
        result[f"login_{name}"]["token"] = json.loads(body)["access_token"]
labeler = token_of("login_labeler1")
reviewer = token_of("login_reviewer1")

# 3) 上传图片 -> 建产品（识别用）
st, body, _ = call("POST", "/uploads", admin_token, file=IMG)
step("upload_image", st, body)
upload_url = json.loads(body)["url"] if st == 200 else None

st, body, _ = call("POST", "/products", admin_token,
                   {"title": "集成验收-无痕软支撑内衣", "sku": "INT-2026-001", "image_url": upload_url})
step("create_product", st, body)
product_id = json.loads(body)["id"] if st == 201 else None

# 4) 识别（真实 Qwen-VL；失败会回退 mock，记录 model 字段）
if product_id:
    t0 = time.time()
    st, body, _ = call("POST", f"/products/{product_id}/recognize", admin_token)
    step("recognize", st, body, f"{time.time()-t0:.1f}s")
    if st == 200:
        attrs = json.loads(body)["attributes"]
        print("   attributes.model =", attrs.get("model"), "items =", len(attrs.get("items", [])))

# 5) 生成文案（DeepSeek 真实调用）
gen_id = None
if product_id:
    t0 = time.time()
    st, body, _ = call("POST", f"/products/{product_id}/generate", admin_token,
                       {"platform": "tiktok", "language": "en", "variant": "stable"})
    step("generate_content", st, body, f"{time.time()-t0:.1f}s")
    if st == 201:
        gen_id = json.loads(body)["id"]
        content = json.loads(body)["content"]
        print("   headline:", str(content.get("headline") or content)[:120])

# 6) 合规检查
if gen_id:
    st, body, _ = call("POST", f"/generations/{gen_id}/compliance", admin_token)
    step("compliance_check", st, body)
    if st == 200:
        d = json.loads(body)
        print("   score/export_allowed:", d["score"], d["export_allowed"], d["counts"])

# 7) 套图生成（需要合规通过）
if product_id and gen_id:
    t0 = time.time()
    st, body, _ = call("POST", f"/products/{product_id}/image-set/generate", admin_token,
                       {"generation_id": gen_id})
    step("gallery_generate", st, body, f"{time.time()-t0:.1f}s")

# 8) 给产品补一张上传图（source=upload），再取长图/导出
if product_id:
    st, body, _ = call("POST", f"/products/{product_id}/images", admin_token, file=IMG)
    step("add_product_image", st, body)
    st, body, _ = call("GET", f"/products/{product_id}/long-image.png", admin_token)
    step("long_image", st, body, f"{len(body)} bytes")
    if st == 200:
        (OUT / "long-image.png").write_bytes(body)

if gen_id:
    st, body, _ = call("POST", f"/generations/{gen_id}/export", admin_token)
    step("export_zip", st, body, f"{len(body)} bytes")
    if st == 200:
        (OUT / "export.zip").write_bytes(body)

# 9) 标注：保存 -> 提交 -> 复核 -> 统计/队列/JSONL
if product_id:
    labels = {"style": "bralette", "cup_size": "75B", "strap": "可调节"}
    st, body, _ = call("PUT", f"/annotations/{product_id}", labeler, {"labels": labels, "notes": "t12 集成验收"})
    step("annotation_save", st, body)
    st, body, _ = call("POST", f"/annotations/{product_id}/submit", labeler, {"labels": labels, "notes": "t12 提交"})
    step("annotation_submit", st, body)
    st, body, _ = call("POST", f"/annotations/{product_id}/review", reviewer,
                       {"decision": "reviewed", "note": "t12 复核通过"})
    step("annotation_review", st, body)
    st, body, _ = call("GET", "/annotations/stats", reviewer)
    step("annotation_stats", st, body)
    st, body, _ = call("GET", "/annotations/queue?status=reviewed", reviewer)
    step("annotation_queue", st, body)
    st, body, _ = call("GET", "/annotations/export", reviewer)
    step("annotation_export", st, body, f"{len(body)} bytes")
    if st == 200:
        (OUT / "annotations.jsonl").write_bytes(body)

# 10) 媒体 / 健康 / 静态资源
if upload_url:
    st, body, _ = call("GET", upload_url.replace("/api/v1", ""), None)
    step("media_get", st, body, upload_url)

for path in ("/health", "/readyz"):
    st, body, _ = call("GET", path)
    step(f"health{path}", st, body)

st, body, _ = call("GET", "/api/v1/health".replace("/api/v1", ""))
print("health-root:", st, body[:200])

print("\nSUMMARY:")
for k, v in result.items():
    print(f"{'PASS' if v['ok'] else 'FAIL'}\t{k}\tHTTP {v['status']}\t{v['note']}")
