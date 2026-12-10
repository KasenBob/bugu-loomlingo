from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app.config import get_settings
from app.models import Generation, Product
from app.services.compliance import check_listing
from app.services.detail_page import build_detail_page

settings = get_settings()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str).encode("utf-8")


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _listing_markdown(product: Product, generation: Generation, report: dict[str, Any]) -> str:
    content = generation.content or {}
    size_chart = content.get("size_chart") or []
    sources = content.get("sources") or []
    bullets = content.get("bullets") or []
    keywords = content.get("keywords") or []

    lines = [
        f"# {_text(content.get('title'))}",
        "",
        f"- SKU: {product.sku}",
        f"- Platform: {generation.platform}",
        f"- Language: {generation.language}",
        f"- Variant: {generation.variant}",
        f"- Model: {_text(content.get('model'))}",
        f"- Generated: {generation.created_at.isoformat() if generation.created_at else ''}",
        "",
        "## Title",
        "",
        _text(content.get("title")),
        "",
        "## Bullet points",
        "",
        *[f"- {_text(item)}" for item in bullets],
        "",
        "## Description",
        "",
        _text(content.get("description")),
        "",
        "## Keywords",
        "",
        ", ".join(_text(item) for item in keywords),
        "",
        "## Size chart (cm)",
        "",
        "| Size | Underbust | Bust |",
        "| --- | --- | --- |",
        *[
            f"| {_text(row.get('size'))} | {_text(row.get('underbust'))} | {_text(row.get('bust'))} |"
            for row in size_chart
            if isinstance(row, dict)
        ],
        "",
        "## Fabric & care",
        "",
        f"- Fabric: {_text(content.get('fabric'))}",
        f"- Care: {_text(content.get('care'))}",
        "",
        "## Sources",
        "",
        *[
            f"- `{_text(item.get('code'))}` {_text(item.get('title'))} — {_text(item.get('note'))}"
            for item in sources
            if isinstance(item, dict)
        ],
        "",
        "## Compliance",
        "",
        f"- Score: {report['score']}",
        f"- Export allowed: {report['export_allowed']}",
        f"- Counts: pass={report['counts']['pass']}, warn={report['counts']['warn']}, high={report['counts']['high']}",
        f"- Rules version: {report['rules_version']}",
        "",
        "> 本文件由布谷织译生成，当前为 Mock 内容；上架前请人工复核平台规则与图片授权。",
        "",
    ]
    return "\n".join(lines)


def _listing_text(product: Product, generation: Generation) -> str:
    content = generation.content or {}
    bullets = content.get("bullets") or []
    keywords = content.get("keywords") or []
    size_chart = content.get("size_chart") or []

    lines = [
        _text(content.get("title")),
        "",
        *[f"- {_text(item)}" for item in bullets],
        "",
        _text(content.get("description")),
        "",
        "Keywords: " + ", ".join(_text(item) for item in keywords),
        "",
        "Size chart (cm):",
        *[
            f"{_text(row.get('size'))}: underbust {_text(row.get('underbust'))}, bust {_text(row.get('bust'))}"
            for row in size_chart
            if isinstance(row, dict)
        ],
        "",
        f"Fabric: {_text(content.get('fabric'))}",
        f"Care: {_text(content.get('care'))}",
        "",
        f"SKU: {product.sku}",
        "",
    ]
    return "\n".join(lines)


def _size_chart_csv(content: dict[str, Any]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["size", "underbust_cm", "bust_cm"])
    for row in content.get("size_chart") or []:
        if isinstance(row, dict):
            writer.writerow([row.get("size", ""), row.get("underbust", ""), row.get("bust", "")])
    return buffer.getvalue().encode("utf-8-sig")


def _media_path(image_url: str | None) -> Path | None:
    if not image_url:
        return None
    if image_url.startswith("/media/"):
        path = Path(settings.storage_dir) / image_url.removeprefix("/media/")
    elif image_url.startswith(("http://", "https://")):
        return None
    else:
        path = Path(image_url)
    return path if path.is_file() else None


def _load_main_image(product: Product) -> tuple[bytes, str] | None:
    path = _media_path(product.image_url)
    if not path:
        return None
    suffix = path.suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
        return None
    return path.read_bytes(), suffix


def _compose_scene(main_bytes: bytes) -> bytes | None:
    try:
        product = Image.open(io.BytesIO(main_bytes)).convert("RGBA")
    except (OSError, ValueError):
        return None

    width, height = 1200, 1600
    canvas = Image.new("RGB", (width, height), (243, 236, 230))
    draw = ImageDraw.Draw(canvas)

    # Soft studio backdrop.
    draw.ellipse((60, 240, 1140, 1080), fill=(232, 219, 209))
    draw.ellipse((180, 360, 1020, 980), fill=(247, 241, 236))
    draw.rectangle((0, 1180, width, height), fill=(14, 27, 33))
    draw.rectangle((0, 1176, width, 1180), fill=(200, 145, 47))

    product.thumbnail((820, 820), Image.LANCZOS)
    x = (width - product.width) // 2
    y = 360 + (720 - product.height) // 2
    draw.rounded_rectangle(
        (x - 24, y - 24, x + product.width + 24, y + product.height + 24),
        radius=30,
        fill=(255, 255, 255),
    )
    canvas.paste(product, (x, y), product)

    try:
        font_big = ImageFont.load_default(size=54)
        font_small = ImageFont.load_default(size=28)
    except TypeError:  # very old Pillow
        font_big = ImageFont.load_default()
        font_small = ImageFont.load_default()

    draw.text((80, 1236), "INVISIBLE UNDER TIGHT TOPS", font=font_big, fill=(255, 255, 255))
    draw.text((80, 1320), "Seamless · Wireless · Everyday", font=font_small, fill=(200, 145, 47))
    draw.text((80, 1380), "LOOMLINGO · PUNING", font=font_small, fill=(160, 180, 174))

    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def build_image_set_export(
    product: Product, images: list[Any], detail_png: bytes | None = None
) -> tuple[bytes, str]:
    files: dict[str, bytes] = {}
    main = _load_main_image(product)
    if main:
        main_bytes, suffix = main
        files[f"images/00-main{suffix}"] = main_bytes
    for index, image in enumerate(images, start=1):
        path = _media_path(getattr(image, "image_url", None))
        if not path:
            continue
        suffix = path.suffix.lower()
        if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", getattr(image, "filename", path.name))
        files[f"images/{index:02d}-{safe}"] = path.read_bytes()
    if detail_png:
        files["images/detail-page.png"] = detail_png
    files["README.txt"] = (
        "布谷织译 · 套图素材包\n"
        "========================\n\n"
        "- images/00-main.*：样衣主图\n"
        "- images/01-*：套图（生成图在前，自定义图在后）\n"
        "- images/detail-page.png：详情长图（如有）\n"
        "- manifest.json：文件清单与来源\n\n"
        "注意：上传图片前请确认你拥有该图片的版权或授权。\n"
    ).encode()
    files["manifest.json"] = _json_bytes(
        {
            "app": "布谷织译",
            "version": "0.1.0",
            "type": "image-set",
            "exported_at": datetime.now(UTC).isoformat(),
            "product": {
                "id": product.id,
                "sku": product.sku,
                "title": product.title,
                "image_url": product.image_url,
            },
            "files": sorted([*files.keys(), "manifest.json"]),
        }
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    safe_sku = re.sub(r"[^A-Za-z0-9_-]+", "", product.sku) or product.id[:8]
    return buffer.getvalue(), f"bugu-images-{safe_sku}.zip"


def build_export(
    generation: Generation,
    product: Product,
    images: list[Any] | None = None,
    detail_png: bytes | None = None,
) -> tuple[bytes, str]:
    content = generation.content or {}
    report = check_listing(generation)
    files: dict[str, bytes] = {}

    files["listing.md"] = _listing_markdown(product, generation, report).encode("utf-8")
    files["listing.txt"] = _listing_text(product, generation).encode("utf-8")
    files["size_chart.csv"] = _size_chart_csv(content)
    files["attributes.json"] = _json_bytes(product.attributes or {})
    files["compliance_report.json"] = _json_bytes(report)

    main = _load_main_image(product)
    if main:
        main_bytes, suffix = main
        files[f"images/main{suffix}"] = main_bytes
        scene = _compose_scene(main_bytes)
        if scene:
            files["images/scene.png"] = scene

    if detail_png:
        files["images/detail-page.png"] = detail_png
    else:
        try:
            files["images/detail-page.png"] = build_detail_page(generation, product)
        except (OSError, ValueError):
            pass

    for index, image in enumerate(images or [], start=1):
        path = _media_path(getattr(image, "image_url", None))
        if not path:
            continue
        suffix = path.suffix.lower()
        if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", getattr(image, "filename", path.name))
        files[f"images/set/{index:02d}-{safe}"] = path.read_bytes()

    files["README.txt"] = (
        "布谷织译 · 出海素材包\n"
        "========================\n\n"
        "包含：\n"
        "- listing.md / listing.txt：标题、卖点、描述、关键词、尺码、面料、洗护、来源\n"
        "- size_chart.csv：可直接导入表格的尺码表\n"
        "- compliance_report.json：8 类规则检查结果\n"
        "- attributes.json：识别出的 8 个结构化属性\n"
        "- images/main.*：原样衣图（如有）\n"
        "- images/scene.png：自动合成的场景图（如有原图）\n"
        "- images/detail-page.png：图文详情页长图（如有原图）\n"
        "- images/set/*：自行上传的套图（如有）\n"
        "- manifest.json：本次导出的元数据\n\n"
        "注意：\n"
        "1. 当前为 Mock 生成内容，上架前必须人工复核事实、平台规则与图片授权。\n"
        "2. 场景图为程序合成的示意素材，不是真实模特图；如需投放，请替换为有授权的实拍图。\n"
        "3. 合规报告只覆盖首版 8 类规则，不替代平台后台审核。\n"
    ).encode()

    manifest = {
        "app": "布谷织译",
        "version": "0.1.0",
        "exported_at": datetime.now(UTC).isoformat(),
        "product": {
            "id": product.id,
            "sku": product.sku,
            "title": product.title,
            "image_url": product.image_url,
        },
        "generation": {
            "id": generation.id,
            "platform": generation.platform,
            "language": generation.language,
            "variant": generation.variant,
            "model": content.get("model"),
            "mock": content.get("mock", True),
            "cost_cny": float(generation.cost_cny) if generation.cost_cny is not None else None,
            "latency_ms": generation.latency_ms,
            "created_at": generation.created_at,
        },
        "compliance": {
            "score": report["score"],
            "export_allowed": report["export_allowed"],
            "counts": report["counts"],
            "rules_version": report["rules_version"],
            "checked_at": report["checked_at"],
        },
        "files": sorted([*files.keys(), "manifest.json"]),
    }
    files["manifest.json"] = _json_bytes(manifest)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)

    safe_sku = re.sub(r"[^A-Za-z0-9_-]+", "", product.sku) or generation.id[:8]
    filename = f"bugu-export-{safe_sku}-{generation.platform}-{generation.language}-{generation.variant}.zip"
    return buffer.getvalue(), filename
