from __future__ import annotations

import io
import re
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.models import Generation, Product
from app.services.detail_page import (
    ATTR_I18N,
    BG,
    CARD,
    GOLD,
    GREEN,
    INK,
    LABELS,
    LINE,
    MUTED,
    PAD,
    SIZE_HEADERS,
    SOFT,
    W,
    _attr,
    _draw_lines,
    _font,
    _localized,
    _media_path,
    _pill,
    _text,
    _wrap,
)

KIND_LABELS: dict[str, dict[str, str]] = {
    "zh": {
        "main": "主图",
        "selling": "卖点图",
        "material": "材质图",
        "size": "尺码图",
        "scene": "场景图",
    },
    "en": {
        "main": "MAIN IMAGE",
        "selling": "WHY IT WORKS",
        "material": "FABRIC & CRAFT",
        "size": "SIZE GUIDE",
        "scene": "EVERYDAY SCENE",
    },
    "id": {
        "main": "GAMBAR UTAMA",
        "selling": "KENAPA COCOK",
        "material": "BAHAN & TEKNIK",
        "size": "PANDUAN UKURAN",
        "scene": "SCENE SEHARI-HARI",
    },
    "th": {
        "main": "ภาพหลัก",
        "selling": "WHY IT WORKS",
        "material": "FABRIC & CRAFT",
        "size": "SIZE GUIDE",
        "scene": "EVERYDAY SCENE",
    },
}


def _lang(generation: Generation) -> str:
    return generation.language if generation.language in LABELS else "en"


def _title(generation: Generation) -> str:
    return _text((generation.content or {}).get("title")) or "Product title"


def _bullets(generation: Generation) -> list[str]:
    values = [str(item).strip() for item in ((generation.content or {}).get("bullets") or []) if str(item).strip()]
    return values[:3] or ["Value translated from the product's craft and material."]


def _product_image(product: Product, box: tuple[int, int]) -> Image.Image | None:
    path = _media_path(product.image_url)
    if not path:
        return None
    try:
        image = Image.open(path)
        return ImageOps.contain(image.convert("RGBA"), box, Image.LANCZOS)
    except (OSError, ValueError):
        return None


def _frame(language: str, height: int = 1200) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    canvas = Image.new("RGB", (W, height), BG)
    draw = ImageDraw.Draw(canvas)
    brand = _font(25, language, bold=True)
    tiny = _font(15, language)
    draw.text((PAD, 42), "布谷织译", font=brand, fill=GREEN)
    draw.text((PAD + 148, 49), "LOOMLINGO · PUNING", font=tiny, fill=MUTED)
    draw.line((PAD, 96, W - PAD, 96), fill=LINE, width=2)
    return canvas, draw


def _footer(draw: ImageDraw.ImageDraw, product: Product, language: str, y: int = 1120) -> None:
    small = _font(16, language)
    draw.line((PAD, y, W - PAD, y), fill=LINE, width=2)
    draw.text((PAD, y + 16), f"SKU {product.sku}", font=small, fill=MUTED)
    note = {"zh": "AI 辅助生成 · 上架前请人工复核", "en": "AI-assisted draft · human review", "id": "Draf AI · tinjau sebelum publikasi", "th": "AI-assisted draft · human review"}.get(language, "AI-assisted draft · human review")
    draw.text((W - PAD - 330, y + 16), note, font=small, fill=MUTED)


def build_main_card(generation: Generation, product: Product) -> bytes:
    language = _lang(generation)
    labels = KIND_LABELS[language]
    canvas, draw = _frame(language)
    title_font = _font(46, language, bold=True)
    body = _font(22, language)
    small = _font(17, language)

    draw.rounded_rectangle((PAD, 124, W - PAD, 860), radius=28, fill=CARD)
    image = _product_image(product, (860, 680))
    if image:
        canvas.paste(image, ((W - image.width) // 2, 124 + (660 - image.height) // 2 + 10), image)
    else:
        draw.text((W // 2 - 90, 450), "PRODUCT IMAGE", font=body, fill=MUTED)

    y = 900
    draw.text((PAD, y), labels["main"], font=small, fill=GOLD)
    y += 34
    title_lines = _wrap(draw, _title(generation), title_font, W - PAD * 2, language)
    y = _draw_lines(draw, title_lines[:2], PAD, y, title_font, INK, 56)
    y += 12
    platform = {"tiktok": "TikTok Shop", "shopee": "Shopee", "lazada": "Lazada"}.get(generation.platform, generation.platform.title())
    _pill(draw, PAD, y, f"{platform} · {labels['main']}", small)
    _footer(draw, product, language)
    return _png(canvas)


def build_selling_card(generation: Generation, product: Product) -> bytes:
    language = _lang(generation)
    labels = KIND_LABELS[language]
    canvas, draw = _frame(language)
    h1 = _font(36, language, bold=True)
    body = _font(24, language)
    small = _font(17, language)

    draw.text((PAD, 132), labels["selling"], font=h1, fill=GREEN)
    draw.text((PAD, 184), _title(generation)[:56], font=small, fill=MUTED)
    y = 236
    for index, bullet in enumerate(_bullets(generation), start=1):
        lines = _wrap(draw, bullet, body, W - PAD * 2 - 110, language)
        card_h = max(156, 48 + len(lines) * 40)
        draw.rounded_rectangle((PAD, y, W - PAD, y + card_h), radius=20, fill=CARD)
        center_y = y + (card_h - 54) // 2
        draw.ellipse((PAD + 30, center_y, PAD + 84, center_y + 54), fill=GREEN)
        draw.text((PAD + 49, center_y + 11), str(index), font=_font(26, language, bold=True), fill=CARD)
        text_y = y + (card_h - len(lines[:3]) * 40) // 2
        _draw_lines(draw, lines[:3], PAD + 116, text_y, body, INK, 40)
        y += card_h + 18
    _footer(draw, product, language)
    return _png(canvas)


def build_material_card(generation: Generation, product: Product) -> bytes:
    language = _lang(generation)
    labels = KIND_LABELS[language]
    page = LABELS[language]
    canvas, draw = _frame(language)
    h1 = _font(36, language, bold=True)
    body = _font(24, language)
    small = _font(18, language)

    draw.text((PAD, 132), labels["material"], font=h1, fill=GREEN)
    content = generation.content or {}
    notes = {
        "zh": [
            "柔软有弹性，贴身穿不闷；适合日常与轻运动。",
            "没有硬钢圈，压力分散在整圈下围。",
            "边缘平整，穿紧身衣不易显痕。",
        ],
        "en": [
            "Soft, stretchy hand-feel; breathable for daily wear.",
            "No hard underwire; pressure spread across the underband.",
            "Smooth edge sits flat under fitted clothing.",
        ],
        "id": [
            "Lembut dan elastis; nyaman dipakai sehari-hari.",
            "Tanpa kawat keras; tekanan tersebar di underband.",
            "Tepi halus, tidak mudah terlihat di pakaian ketat.",
        ],
        "th": [
            "Soft, stretchy hand-feel; breathable for daily wear.",
            "No hard underwire; pressure spread across the underband.",
            "Smooth edge sits flat under fitted clothing.",
        ],
    }[language]
    facts = [
        (page["fabric_label"], _text(content.get("fabric")) or _attr(product, "fabric")),
        (page["craft_label"], _localized(_attr(product, "craft"), language)),
        (page["lace_label"], _localized(_attr(product, "lace"), language)),
    ]
    y = 206
    for index, (label, value) in enumerate(facts):
        draw.rounded_rectangle((PAD, y, W - PAD, y + 192), radius=22, fill=CARD)
        draw.text((PAD + 32, y + 24), label.upper(), font=small, fill=GOLD)
        _draw_lines(draw, _wrap(draw, value, body, W - PAD * 2 - 64, language)[:2], PAD + 32, y + 58, body, INK, 38)
        _draw_lines(draw, _wrap(draw, notes[index], _font(19, language), W - PAD * 2 - 64, language)[:2], PAD + 32, y + 128, _font(19, language), MUTED, 30)
        y += 210
    _footer(draw, product, language)
    return _png(canvas)


def build_size_card(generation: Generation, product: Product) -> bytes:
    language = _lang(generation)
    labels = KIND_LABELS[language]
    page = LABELS[language]
    canvas, draw = _frame(language)
    h1 = _font(36, language, bold=True)
    small = _font(19, language)
    body = _font(22, language)

    draw.text((PAD, 132), labels["size"], font=h1, fill=GREEN)
    draw.text((PAD, 190), page["size_note"], font=small, fill=MUTED)
    rows = [row for row in ((generation.content or {}).get("size_chart") or []) if isinstance(row, dict)]
    headers = SIZE_HEADERS.get(language, SIZE_HEADERS["en"])
    top = 250
    row_h = 86
    draw.rounded_rectangle((PAD, top, W - PAD, top + row_h * (len(rows) + 1)), radius=16, fill=CARD)
    draw.rectangle((PAD, top, W - PAD, top + row_h), fill=GREEN)
    col_x = [PAD + 36, PAD + 300, PAD + 630]
    for label, x in zip(headers, col_x):
        draw.text((x, top + 28), label, font=small, fill=CARD)
    for index, row in enumerate(rows, start=1):
        y = top + index * row_h
        if index % 2 == 0:
            draw.rectangle((PAD, y, W - PAD, y + row_h), fill=SOFT)
        for value, x in zip([row.get("size", ""), row.get("underbust", ""), row.get("bust", "")], col_x):
            draw.text((x, y + 26), _text(value), font=body, fill=INK)
    note = {
        "zh": "请按实际下胸围与上胸围选择；亚洲尺码与欧美尺码不同。",
        "en": "Measure your underbust and bust; Asian sizing differs from EU/US sizing.",
        "id": "Ukur underbust dan bust; ukuran Asia berbeda dari EU/US.",
        "th": "Measure your underbust and bust; Asian sizing differs.",
    }.get(language, "Measure your underbust and bust.")
    draw.text((PAD, top + row_h * (len(rows) + 1) + 34), note, font=small, fill=MUTED)
    _footer(draw, product, language)
    return _png(canvas)


def build_scene_card(generation: Generation, product: Product) -> bytes:
    language = _lang(generation)
    labels = KIND_LABELS[language]
    canvas = Image.new("RGB", (W, 1500), (234, 242, 239))
    draw = ImageDraw.Draw(canvas)
    brand = _font(25, language, bold=True)
    tiny = _font(15, language)
    draw.text((PAD, 46), "布谷织译", font=brand, fill=GREEN)
    draw.text((PAD + 148, 53), "LOOMLINGO · PUNING", font=tiny, fill=MUTED)

    image = _product_image(product, (820, 720))
    if image:
        canvas.paste(image, ((W - image.width) // 2, 210 + (680 - image.height) // 2), image)
    else:
        draw.text((W // 2 - 90, 500), "PRODUCT IMAGE", font=_font(24, language), fill=MUTED)

    band_top = 1030
    draw.rectangle((0, band_top, W, 1500), fill=INK)
    draw.rectangle((0, band_top, W, band_top + 10), fill=GOLD)
    draw.text((PAD, band_top + 60), labels["scene"], font=_font(22, language, bold=True), fill=GOLD)
    title_lines = _wrap(draw, _title(generation), _font(52, language, bold=True), W - PAD * 2, language)
    _draw_lines(draw, title_lines[:2], PAD, band_top + 108, _font(52, language, bold=True), CARD, 64)
    tagline = {"zh": "无钢圈 · 透气 · 日常通勤", "en": "WIRELESS · BREATHABLE · EVERYDAY", "id": "TANPA KAWAT · BERNAPAS · HARIAN", "th": "WIRELESS · BREATHABLE · EVERYDAY"}.get(language, "WIRELESS · BREATHABLE · EVERYDAY")
    draw.text((PAD, band_top + 300), tagline, font=_font(24, language), fill=(207, 224, 218))
    draw.text((PAD, band_top + 372), f"SKU {product.sku}", font=_font(16, language), fill=(150, 174, 168))
    return _png(canvas)


def _png(canvas: Image.Image) -> bytes:
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def build_image_set(generation: Generation, product: Product) -> list[tuple[str, bytes]]:
    return [
        ("main", build_main_card(generation, product)),
        ("selling", build_selling_card(generation, product)),
        ("material", build_material_card(generation, product)),
        ("size", build_size_card(generation, product)),
        ("scene", build_scene_card(generation, product)),
    ]
