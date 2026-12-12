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




def _upload_guide(product: Product, generation: Generation, report: dict[str, Any]) -> str:
    platform = generation.platform
    language = generation.language
    platform_label = {
        "tiktok": "TikTok Shop",
        "shopee": "Shopee",
        "lazada": "Lazada",
    }.get(platform, platform)
    return f"""# 布谷织译 · 素材上传教程

本素材包对应：**{product.title}**（SKU: {product.sku}）
目标平台：**{platform_label}**　目标语言：**{language}**　合规分：**{report['score']}**

## 一、包里有什么，分别怎么用

| 文件 | 用途 | 上传到平台哪里 |
| --- | --- | --- |
| `listing.txt` | 纯文本标题、卖点、描述、关键词、尺码、成分洗护 | 复制到商品后台的标题/描述/关键词输入框 |
| `listing.md` | 带结构的完整文案，便于人工核对 | 不直接上传，作为校对稿 |
| `size_chart.csv` | 尺码表（cm） | 商品后台的 Size Chart / 尺码表导入，或按行手工填 |
| `attributes.json` | 识别出的 8 个属性 | 对照填写商品属性/类目属性 |
| `compliance_report.json` | 合规检查结果 | 不上传；上架前自己留档 |
| `images/main.*` | 原样衣主图 | 商品主图第 1 张 |
| `images/detail-page.png` | 详情长图 | 商品详情描述区/长图模块 |
| `images/scene.png` | 程序合成的场景图 | 商品副图/场景图位；如平台要求实拍，请替换 |
| `images/set/*` | 套图（主图/卖点/材质/尺码/场景） | 商品副图，按文件名顺序上传 |
| `manifest.json` | 本次导出的元数据 | 不上传；技术留档 |

## 二、推荐上传顺序

1. **先看合规报告**：确认 `compliance_report.json` 里 `export_allowed` 为 `true`；有 `warn`/`high` 先回系统修。
2. **传主图**：`images/main.*` 放第 1 张；平台一般要求 1:1 或 3:4，白底/浅底，主体完整。
3. **传副图/套图**：`images/set/01-*` 到 `05-*` 按顺序传；`images/scene.png` 可放最后一张。
4. **填标题与卖点**：从 `listing.txt` 复制标题、5 条卖点；不要一次把整段描述塞进标题。
5. **填描述**：复制 `listing.txt` 的 Description；如平台限制字数，优先保留前三段和尺码提示。
6. **填尺码表**：优先导入 `size_chart.csv`；不能导入就按 `S/M/L/XL` 逐行填下胸围、上胸围（cm）。
7. **填属性**：按 `attributes.json` 填品类、杯型、肩带、花边、面料、工艺、风格、卖点。
8. **传详情长图**：`images/detail-page.png` 放详情区；若平台限制高度，可切成 2–3 段上传。
9. **提交前复核**：成分百分比、原产地、尺码单位、图片授权四项，必须和实物/洗标一致。

## 三、平台入口（以各平台当前后台为准）

### TikTok Shop
- 入口：Seller Center → Products → Add product
- 主图/副图：Product images；建议 1:1，至少 3 张
- 标题/卖点：Product title + Description；卖点可放描述前 5 行
- 尺码：Size chart（如类目支持）；不支持就写进 Description
- 注意：TikTok Shop 对功效、绝对化、促销表述审核较严，先过合规再上架

### Shopee
- 入口：Seller Centre → Products → Add New Product
- 图片：Product Images；主图 1:1，副图按套图顺序
- 描述：Description；关键词自然写入，不要堆砌
- 尺码：Size Chart / Variation；可用 CSV 对照手工填
- 注意：不同站点（MY/ID/TH/PH/VN）尺码和进口商要求不同，按目标站点补

### Lazada
- 入口：Seller Center → Products → Create Product
- 图片：Main Image + Gallery；按平台比例裁切
- 属性：类目属性必填项较多，用 `attributes.json` 对照
- 尺码：Size Chart 模块；没有就写进 Description
- 注意：Lazada 对品牌/授权、原产地、进口商信息更敏感

## 四、常见问题

- **标题太长**：先删修饰词，保留“品类 + 杯型 + 核心卖点 + 适用场景”。
- **尺码表导入失败**：用 `size_chart.csv` 的列名对照平台模板改表头，再导入。
- **详情长图太高**：按 2–3 段切，文件名加 `-1/-2/-3` 后按顺序上传。
- **平台说图片不规范**：优先换回 `images/main.*` 原图；合成场景图只作辅助。
- **成分/原产地被驳回**：以洗标、检测报告、备案资料为准，不要用 AI 猜。

> 本教程由布谷织译生成，平台后台字段会变；上传前以平台当前页面为准。
"""


def _image_set_guide(product: Product) -> str:
    return f"""# 布谷织译 · 套图上传教程

本套图对应：**{product.title}**（SKU: {product.sku}）

## 文件顺序

1. `images/00-main.*`：原样衣主图，放商品第 1 张。
2. `images/01-*` ~ `05-*`：套图，按文件名顺序放副图；顺序与系统里拖动后的顺序一致。
3. `images/detail-page.png`：详情长图，放详情描述区。
4. `manifest.json`：文件清单，不上传。

## 上传建议

- 主图用 1:1 或 3:4，主体完整、背景干净。
- 卖点图/材质图/尺码图/场景图按 01→05 顺序上传，不要打乱。
- 平台限制副图数量时，优先保留主图、卖点图、尺码图、场景图。
- 合成场景图如平台要求实拍，请替换为有授权的实拍图。
- 上传前确认图片版权/模特授权；不要上传无水印但无授权的图片。

> 平台后台字段会变，上传前以平台当前页面为准。
"""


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
    files["upload-guide.md"] = _image_set_guide(product).encode("utf-8")
    files["README.txt"] = (
        "布谷织译 · 套图素材包\n"
        "========================\n\n"
        "- images/00-main.*：样衣主图\n"
        "- images/01-*：套图（生成图在前，自定义图在后）\n"
        "- images/detail-page.png：详情长图（如有）\n"
        "- upload-guide.md：各文件上传顺序与平台注意事项\n"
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

    files["upload-guide.md"] = _upload_guide(product, generation, report).encode("utf-8")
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
        "- upload-guide.md：每个文件上传到哪个平台字段、按什么顺序传\n"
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
