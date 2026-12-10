from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.config import get_settings
from app.models import Generation, Product

settings = get_settings()

W = 1200
PAD = 72
BG = (242, 245, 246)
CARD = (255, 255, 255)
INK = (31, 42, 42)
MUTED = (91, 107, 107)
GREEN = (15, 107, 92)
GOLD = (200, 145, 47)
LINE = (225, 233, 230)
SOFT = (247, 250, 249)

ATTR_I18N: dict[str, dict[str, str]] = {
    "无钢圈": {"en": "Wireless", "id": "Tanpa kawat", "th": "ไร้โครง"},
    "果冻条": {"en": "Jelly-strip support", "id": "Bantalan jelly", "th": "โครงเจลลี่"},
    "无感标签": {"en": "Tagless", "id": "Tanpa label", "th": "ไม่มีป้าย"},
    "果冻条+无钢圈": {"en": "Jelly-strip + wireless", "id": "Jelly + tanpa kawat", "th": "เจลลี่ + ไร้โครง"},
    "光面": {"en": "Smooth finish", "id": "Permukaan halus", "th": "ผิวเรียบ"},
    "无痕冰丝": {"en": "Seamless ice-silk", "id": "Ice-silk mulus", "th": "ไอซ์ซิลค์เนียน"},
    "蕾丝": {"en": "Lace", "id": "Renda", "th": "ลูกไม้"},
    "蕾丝/网纱": {"en": "Lace / mesh", "id": "Renda / mesh", "th": "ลูกไม้ / ตาข่าย"},
    "可拆卸": {"en": "Removable", "id": "Bisa dilepas", "th": "ถอดได้"},
    "固定": {"en": "Fixed", "id": "Tetap", "th": "ติดตั้ง"},
}

SIZE_HEADERS: dict[str, list[str]] = {
    "zh": ["尺码", "下胸围", "上胸围"],
    "en": ["Size", "Underbust", "Bust"],
    "id": ["Ukuran", "Underbust", "Bust"],
    "th": ["ขนาด", "รอบใต้หน้าอก", "รอบอก"],
}

LABELS: dict[str, dict[str, str]] = {
    "zh": {
        "why": "为什么值得",
        "fabric": "材质与工艺",
        "size": "尺码",
        "care": "洗护",
        "fabric_label": "面料",
        "craft_label": "工艺",
        "lace_label": "花边",
        "size_note": "下胸围 / 上胸围（cm）",
        "generated": "AI 辅助生成 · 上架前请人工复核",
    },
    "en": {
        "why": "WHY IT WORKS",
        "fabric": "FABRIC & CRAFT",
        "size": "SIZE",
        "care": "CARE",
        "fabric_label": "Fabric",
        "craft_label": "Craft",
        "lace_label": "Trim",
        "size_note": "Underbust / Bust (cm)",
        "generated": "AI-assisted draft · human review before publishing",
    },
    "id": {
        "why": "KENAPA COCOK",
        "fabric": "BAHAN & TEKNIK",
        "size": "UKURAN",
        "care": "PERAWATAN",
        "fabric_label": "Bahan",
        "craft_label": "Teknik",
        "lace_label": "Detail",
        "size_note": "Underbust / Bust (cm)",
        "generated": "Draf berbantuan AI · tinjau sebelum publikasi",
    },
    "th": {
        "why": "จุดเด่น",
        "fabric": "เนื้อผ้าและงานตัดเย็บ",
        "size": "ขนาด",
        "care": "การดูแล",
        "fabric_label": "เนื้อผ้า",
        "craft_label": "งานตัดเย็บ",
        "lace_label": "ขอบลูกไม้",
        "size_note": "รอบใต้หน้าอก / รอบอก (ซม.)",
        "generated": "ร่างโดย AI · โปรดตรวจสอบก่อนเผยแพร่",
    },
}


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _font(size: int, language: str, bold: bool = False) -> ImageFont.FreeTypeFont:
    if language == "th":
        candidates = [
            "/System/Library/Fonts/Supplemental/Ayuthaya.ttf",
            "/System/Library/Fonts/Supplemental/Thonburi.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansThai-Regular.ttf",
        ]
    elif bold:
        candidates = [
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        ]
    else:
        candidates = [
            "/System/Library/Fonts/STHeiti Light.ttc",
            "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size, index=0)
            except (OSError, ValueError):
                continue
    return ImageFont.load_default(size=size)


def _wrap(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    language: str,
) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text or "").strip()
    if not text:
        return []
    lines: list[str] = []
    for paragraph in text.split("\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        units = list(paragraph) if language in {"zh", "th"} else paragraph.split(" ")
        current = ""
        for unit in units:
            separator = "" if language in {"zh", "th"} or not current else " "
            candidate = f"{current}{separator}{unit}"
            if draw.textlength(candidate, font=font) <= max_width or not current:
                current = candidate
            else:
                lines.append(current)
                current = unit
        if current:
            lines.append(current)
    return lines


def _draw_lines(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    x: int,
    y: int,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    line_height: int,
) -> int:
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_height
    return y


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


def _load_product_image(product: Product) -> Image.Image | None:
    path = _media_path(product.image_url)
    if not path:
        return None
    try:
        image = Image.open(path)
        return ImageOps.contain(image.convert("RGBA"), (900, 700), Image.LANCZOS)
    except (OSError, ValueError):
        return None


def _pill(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, font: ImageFont.FreeTypeFont) -> int:
    width = int(draw.textlength(text, font=font)) + 28
    draw.rounded_rectangle((x, y, x + width, y + 38), radius=19, fill=(234, 244, 240))
    draw.text((x + 14, y + 9), text, font=font, fill=GREEN)
    return width


def build_detail_page(generation: Generation, product: Product) -> bytes:
    content = generation.content or {}
    language = generation.language if generation.language in LABELS else "en"
    labels = LABELS[language]

    width, height = W, 4200
    canvas = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(canvas)

    title_font = _font(54, language, bold=True)
    h1_font = _font(34, language, bold=True)
    body_font = _font(24, language)
    small_font = _font(19, language)
    tiny_font = _font(16, language)
    brand_font = _font(26, "zh", bold=True)

    # Brand header.
    draw.text((PAD, 42), "布谷织译", font=brand_font, fill=GREEN)
    draw.text((PAD + 150, 50), "LOOMLINGO · PUNING", font=tiny_font, fill=MUTED)
    draw.line((PAD, 96, W - PAD, 96), fill=LINE, width=2)

    # Hero card.
    top = 126
    draw.rounded_rectangle((PAD, top, W - PAD, top + 760), radius=28, fill=CARD)
    image = _load_product_image(product)
    if image:
        x = (W - image.width) // 2
        y = top + (700 - image.height) // 2 + 10
        canvas.paste(image, (x, y), image)
    else:
        draw.text((W // 2 - 90, top + 350), "PRODUCT IMAGE", font=small_font, fill=MUTED)

    # Title and intro.
    y = top + 800
    title_lines = _wrap(draw, _text(content.get("title")), title_font, W - PAD * 2, language)
    y = _draw_lines(draw, title_lines[:3], PAD, y, title_font, INK, 66)
    y += 8

    description = _text(content.get("description"))
    intro = re.split(r"(?<=[.!?。！？])\s+", description)[0] if description else ""
    intro_lines = _wrap(draw, intro, body_font, W - PAD * 2, language)
    y = _draw_lines(draw, intro_lines[:4], PAD, y, body_font, MUTED, 38)
    y += 12

    platform = {"tiktok": "TikTok Shop", "shopee": "Shopee", "lazada": "Lazada"}.get(generation.platform, generation.platform.title())
    language_name = {"zh": "中文", "en": "English", "id": "Bahasa Indonesia", "th": "ภาษาไทย"}.get(language, language)
    _pill(draw, PAD, y, f"{platform} · {language_name}", small_font)
    y += 64

    # Why it works.
    draw.text((PAD, y), labels["why"], font=h1_font, fill=GREEN)
    y += 58
    bullets = [str(item) for item in (content.get("bullets") or []) if str(item).strip()][:3]
    if not bullets:
        bullets = ["Value translated from the product's craft and material."]
    for index, bullet in enumerate(bullets, start=1):
        lines = _wrap(draw, bullet, body_font, W - PAD * 2 - 96, language)
        card_h = max(96, 32 + len(lines) * 36)
        draw.rounded_rectangle((PAD, y, W - PAD, y + card_h), radius=18, fill=CARD)
        draw.ellipse((PAD + 24, y + 24, PAD + 64, y + 64), fill=GREEN)
        draw.text((PAD + 38, y + 31), str(index), font=small_font, fill=CARD)
        _draw_lines(draw, lines, PAD + 88, y + 28, body_font, INK, 36)
        y += card_h + 12
    y += 24

    # Fabric & craft.
    draw.text((PAD, y), labels["fabric"], font=h1_font, fill=GREEN)
    y += 58
    facts = [
        (labels["fabric_label"], _text(content.get("fabric"))),
        (labels["craft_label"], _localized(_attr(product, "craft"), language)),
        (labels["lace_label"], _localized(_attr(product, "lace"), language)),
    ]
    row_h = 92
    draw.rounded_rectangle((PAD, y, W - PAD, y + row_h * len(facts)), radius=18, fill=CARD)
    for index, (label, value) in enumerate(facts):
        row_y = y + index * row_h
        draw.text((PAD + 28, row_y + 20), label, font=small_font, fill=MUTED)
        value_lines = _wrap(draw, value, body_font, W - PAD * 2 - 240, language)
        _draw_lines(draw, value_lines[:2], PAD + 210, row_y + 18, body_font, INK, 34)
        if index < len(facts) - 1:
            draw.line((PAD + 28, row_y + row_h, W - PAD - 28, row_y + row_h), fill=LINE, width=1)
    y += row_h * len(facts) + 40

    # Size chart.
    draw.text((PAD, y), labels["size"], font=h1_font, fill=GREEN)
    y += 54
    draw.text((PAD, y), labels["size_note"], font=small_font, fill=MUTED)
    y += 38
    rows = [row for row in (content.get("size_chart") or []) if isinstance(row, dict)]
    table_top = y
    row_h = 54
    draw.rounded_rectangle((PAD, table_top, W - PAD, table_top + row_h * (len(rows) + 1)), radius=12, fill=CARD)
    headers = SIZE_HEADERS.get(language, SIZE_HEADERS["en"])
    col_x = [PAD + 28, PAD + 330, PAD + 640]
    draw.rectangle((PAD, table_top, W - PAD, table_top + row_h), fill=GREEN)
    for label, x in zip(headers, col_x):
        draw.text((x, table_top + 14), label, font=small_font, fill=CARD)
    for index, row in enumerate(rows, start=1):
        row_y = table_top + index * row_h
        if index % 2 == 0:
            draw.rectangle((PAD, row_y, W - PAD, row_y + row_h), fill=SOFT)
        for value, x in zip(
            [row.get("size", ""), row.get("underbust", ""), row.get("bust", "")], col_x
        ):
            draw.text((x, row_y + 14), _text(value), font=small_font, fill=INK)
    y = table_top + row_h * (len(rows) + 1) + 40

    # Care.
    draw.text((PAD, y), labels["care"], font=h1_font, fill=GREEN)
    y += 54
    care_lines = _wrap(draw, _text(content.get("care")), body_font, W - PAD * 2 - 48, language)
    care_h = max(86, 28 + len(care_lines) * 34)
    draw.rounded_rectangle((PAD, y, W - PAD, y + care_h), radius=16, fill=CARD)
    _draw_lines(draw, care_lines, PAD + 24, y + 20, body_font, INK, 34)
    y += care_h + 36

    # Footer.
    draw.line((PAD, y, W - PAD, y), fill=LINE, width=2)
    y += 22
    draw.text((PAD, y), f"SKU {product.sku}", font=small_font, fill=MUTED)
    draw.text((W - PAD - 470, y), labels["generated"], font=tiny_font, fill=MUTED)
    y += 42

    canvas = canvas.crop((0, 0, W, min(height, y + 24)))
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _localized(value: str, language: str) -> str:
    if language == "zh" or not value:
        return value
    return ATTR_I18N.get(value, {}).get(language, value)


def _attr(product: Product, key: str) -> str:
    attributes = product.attributes or {}
    items = attributes.get("items", {}) if isinstance(attributes, dict) else {}
    item = items.get(key)
    if not isinstance(item, dict):
        return ""
    value = item.get("value")
    if isinstance(value, list):
        return " / ".join(str(part) for part in value)
    return _text(value)
