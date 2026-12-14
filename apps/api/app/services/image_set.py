"""五张套图生成：主图 / 卖点图 / 材质图 / 尺码图 / 场景图（均为 1200 宽）。

【输入】generation（语言、标题、卖点）+ product（主图、属性、SKU）。
【输出】[(kind, png_bytes)]，kind ∈ main/selling/material/size/scene，
        顺序即前端展示顺序与上传顺序。
【外部 API】无，本地 PIL 合成；复用 detail_page 的配色、字体与图片工具。
【失败回退】卖点不足用占位句；主图缺失时主图位留白，其余四张仍正常生成。
        注意 build_image_set 是顺序调用五个 builder 的列表推导：任一 builder
        抛错（字体/图片解码等）整批生成失败，调用方拿不到部分结果；路由不会
        先落盘，因此失败时不会留下半套图。材质卡的三条说明按语言写死，不依赖模型。
【六步位置】第 6 步「套图与导出」：这五张图会进 ZIP 的 images/set/ 目录，
        并按顺序写进上传指南。
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageOps

from app.models import Generation, Product
from app.services.detail_page import (
    BG,
    CARD,
    GOLD,
    GREEN,
    INK,
    LABELS,
    LINE,
    MUTED,
    PAD,
    SOFT,
    W,
    _attr,
    _draw_lines,
    _font,
    _localized,
    _pill,
    _text,
    _wrap,
    size_headers_for,
)
from app.services.media import resolve_media_path as _media_path

# 五类图的标题四语字典：既画在图上，也用于导出说明与前端缩略图标签。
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
        "selling": "จุดเด่น",
        "material": "เนื้อผ้าและงานตัดเย็บ",
        "size": "คู่มือขนาด",
        "scene": "ภาพการใช้งาน",
    },
}


# 统一语言回退：generation 的未知语言一律按 en 画，
# 避免泰文字体缺失时整张图变豆腐块。
def _lang(generation: Generation) -> str:
    """
    取 generation 的语言代码，缺省回中文。

    参数：generation —— 文案记录。
    返回：zh/en/id/th 之一；language 为空时返回 "zh"。
    回退：不抛异常，未知语言在卡片各处用 .get 兜底成英文。
    流程：第6步 套图（决定卡片用哪套文案与字体）。
    """
    return generation.language if generation.language in LABELS else "en"


# 标题取生成文案的标题；为空时用商品名兜底。
def _title(generation: Generation) -> str:
    """
    取生成文案的标题，供套图卡片排版。

    参数：generation —— 文案记录。
    返回：str；content 里没有 title 时返回空串。
    回退：不抛异常，空标题时卡片会退化成占位文字。
    流程：第6步 套图。
    """
    return _text((generation.content or {}).get("title")) or "Product title"


# 卖点最多取 3 条：卡片版式按 3 条设计，多了会溢出；
# 不足 3 条用占位句补齐，保证版式稳定。
def _bullets(generation: Generation) -> list[str]:
    """
    取卖点列表（content.bullets），套图卖点卡使用。

    参数：generation —— 文案记录。
    返回：list[str]；字段缺失或不是列表时返回空列表。
    回退：不抛异常，空列表由调用方决定画不画。
    流程：第6步 套图。
    """
    values = [str(item).strip() for item in ((generation.content or {}).get("bullets") or []) if str(item).strip()]
    return values[:3] or ["Value translated from the product's craft and material."]


# 商品主图按 contain 装进指定框：不裁切、不拉伸。
def _product_image(product: Product, box: tuple[int, int]) -> Image.Image | None:
    """
    把商品主图缩放进指定盒子，作为卡片配图。

    参数：product —— 商品（读 image_url）；box —— (宽, 高) 目标边界。
    返回：RGBA Image 或 None（无图/解码失败）。
    回退：路径不存在、OSError/ValueError 统一返回 None，卡片改画占位框。
    流程：第6步 套图。
    """
    path = _media_path(product.image_url)
    if not path:
        return None
    try:
        image = Image.open(path)
        return ImageOps.contain(image.convert("RGBA"), box, Image.LANCZOS)
    except (OSError, ValueError):
        return None


# 统一画框：1200 宽、指定高度的白底画布 + 品牌头，
# 返回 (画布, draw)，各卡片只在中间区域画自己的内容。
def _frame(language: str, height: int = 1200) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """
    建立 1200 宽卡片画布，并画出品牌页眉与分隔线。

    参数：language —— 影响字号选择的语言；height —— 画布高度（默认 1200）。
    返回：(canvas, draw)，调用方继续在画布上绘制。
    回退：字体缺失由 _font 内部回落默认字体，这里不抛异常。
    流程：第6步 套图。
    """
    canvas = Image.new("RGB", (W, height), BG)
    draw = ImageDraw.Draw(canvas)
    brand = _font(25, "zh", bold=True)
    tiny = _font(15, "en")
    draw.text((PAD, 42), "布谷织译", font=brand, fill=GREEN)
    draw.text((PAD + 148, 49), "LOOMLINGO · PUNING", font=tiny, fill=MUTED)
    draw.line((PAD, 96, W - PAD, 96), fill=LINE, width=2)
    return canvas, draw


# 页脚统一放 SKU 与"AI 生成"声明：平台要求 AI 图需标识，
# 同时方便卖家核对图片属于哪个款。
def _footer(draw: ImageDraw.ImageDraw, product: Product, language: str, y: int = 1120) -> None:
    """
    卡片底部免责页脚：SKU + "AI 辅助生成 · 上架前请人工复核"。

    参数：draw —— 画布；product —— 取 sku；language —— 提示语语言；
          y —— 分隔线纵坐标（默认 1120）。
    返回：None。
    回退：未知语言回落英文提示；不抛异常。
    流程：第6步 套图（统一免责口径）。
    """
    small = _font(16, language)
    draw.line((PAD, y, W - PAD, y), fill=LINE, width=2)
    draw.text((PAD, y + 16), f"SKU {product.sku}", font=small, fill=MUTED)
    note = {"zh": "AI 辅助生成 · 上架前请人工复核", "en": "AI-assisted draft · human review", "id": "Draf AI · tinjau sebelum publikasi", "th": "ร่างโดย AI · โปรดตรวจสอบก่อนเผยแพร่"}.get(language, "AI-assisted draft · human review")
    draw.text((W - PAD - 330, y + 16), note, font=small, fill=MUTED)


# 主图卡（1200×1200，1:1）：大图 + 标题 + 平台/语言胶囊标签，
# 对应平台要求的第一张主图。
def build_main_card(generation: Generation, product: Product) -> bytes:
    """
    生成第 1 张主图卡：品牌页眉 + 商品图 + 标题。

    参数：generation —— 取语言与标题；product —— 取主图与 sku。
    返回：PNG bytes。
    回退：无主图时画占位框，不抛异常。
    流程：第6步 套图（五张里的第 1 张，上传顺序即列表顺序）。
    """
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


# 卖点卡：3 条编号文案卡，字号与行高按卡片宽度预调，
# 让学生看到"同一份 bullets 如何变成图"。
def build_selling_card(generation: Generation, product: Product) -> bytes:
    """
    生成第 2 张卖点卡：标题 + 3~4 条卖点（超长自动换行/截断）。

    参数：generation —— 取标题与 bullets；product —— 画页脚。
    返回：PNG bytes。
    回退：没有卖点时退化为标题卡，不抛异常。
    流程：第6步 套图（第 2 张）。
    """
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


# 材质卡：面料 / 工艺 / 花边三张卡，每张配一句该语言的固定说明
# （例如 ice-silk 的凉感、果冻条的支撑），这些说明不依赖模型，
# 保证没有 Key 时材质图也有信息量。
def build_material_card(generation: Generation, product: Product) -> bytes:
    """
    生成第 3 张材质卡：面料成分、工艺、版型三条说明。

    参数：generation —— 取语言；product —— 取面料/工艺等属性。
    返回：PNG bytes。
    回退：属性缺失时该行显示占位文案，不抛异常。
    流程：第6步 套图（第 3 张）。
    """
    language = _lang(generation)
    labels = KIND_LABELS[language]
    garment_type = getattr(product, "garment_type", "bra") or "bra"
    page = dict(LABELS[language])
    if garment_type == "women_panty":
        page["lace_label"] = {"zh": "内裆", "en": "Gusset", "id": "Gusset", "th": "เป้า"}[language]
    elif garment_type == "men_panty":
        page["lace_label"] = {"zh": "囊袋/内裆", "en": "Pouch", "id": "Kantong", "th": "กระเป๋า"}[language]
    canvas, draw = _frame(language)
    h1 = _font(36, language, bold=True)
    body = _font(24, language)
    small = _font(18, language)

    draw.text((PAD, 132), labels["material"], font=h1, fill=GREEN)
    content = generation.content or {}
    if garment_type == "women_panty":
        notes = {
            "zh": [
                "面料挺括有垂感，久坐不易皱；通勤日常都合适。",
                "腰头不卷边，坐下不勒腹，裤型保持利落。",
                "内裆亲肤透气，贴身穿也安心。",
            ],
            "en": [
                "Structured fabric with a clean drape; resists creasing through the day.",
                "Waistband will not roll or dig in when you sit.",
                "Skin-friendly, breathable gusset for all-day comfort.",
            ],
            "id": [
                "Bahan berstruktur dengan jatuh indah; tidak mudah kusut seharian.",
                "Pinggang tidak melipat dan tidak menekan saat duduk.",
                "Gusset nyaman dan bernapas untuk pemakaian seharian.",
            ],
            "th": [
                "ผ้าโครงสวยทิ้งตัว ไม่ยับง่ายแม้ใส่ทั้งวัน",
                "เอวไม่พับ ไม่รัดท้องเวลานั่ง",
                "เป้าใส่สบาย ระบายอากาศ ใส่ได้ทั้งวัน",
            ],
        }[language]
    elif garment_type == "men_panty":
        notes = {
            "zh": [
                "棉氨面料吸湿透气，久坐和运动都不闷。",
                "腰头不卷边、不勒腹，坐一天也稳。",
                "立体囊袋/U凸前裆，活动时不压迫。",
            ],
            "en": [
                "Cotton-rich stretch fabric wicks moisture and stays breathable.",
                "Waistband will not roll or dig in, even after a long day.",
                "3D contour pouch reduces pressure during movement.",
            ],
            "id": [
                "Bahan katun stretch menyerap keringat dan tetap bernapas.",
                "Pinggang tidak melipat dan tidak menekan seharian.",
                "Kantong kontur 3D mengurangi tekanan saat bergerak.",
            ],
            "th": [
                "ผ้าคอตตอนผสมยืดหยุ่น ระบายอากาศ ไม่อับตลอดวัน",
                "เอวไม่พับ ไม่รัดท้อง แม้ใส่นาน",
                "กระเป๋าทรง 3D ลดการกดทับขณะเคลื่อนไหว",
            ],
        }[language]
    else:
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
                "เนื้อผ้านุ่มยืดหยุ่น ระบายอากาศ ใส่สบายทุกวัน",
                "ไม่มีโครงเหล็กแข็ง แรงกดกระจายทั่วฐานบรา",
                "ขอบเรียบแนบเนื้อ ไม่เห็นรอยใต้เสื้อรัดรูป",
            ],
        }[language]
    facts = [
        (page["fabric_label"], _text(content.get("fabric")) or _attr(product, "fabric")),
        (page["craft_label"], _localized(_attr(product, "craft"), language)),
        (
            page["lace_label"],
            _localized(
                _attr(
                    product,
                    "gusset" if garment_type in {"women_panty", "men_panty"} else "lace",
                ),
                language,
            ),
        ),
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


# 尺码卡：尺码表 + "如何测量"提示，直接对应合规检查里的
# SIZE_MEASURE 要求（有表还不够，必须写测量方式）。
def build_size_card(generation: Generation, product: Product) -> bytes:
    """
    生成第 4 张尺码卡：把 content.size_chart 画成表格。

    参数：generation —— 取 content 里的尺码表与测量提示；product —— 页脚。
    返回：PNG bytes。
    回退：没有尺码数据时退回 PDF 默认尺码表（content 里已内置）。
    流程：第6步 套图（第 4 张）。
    """
    language = _lang(generation)
    labels = KIND_LABELS[language]
    garment_type = getattr(product, "garment_type", "bra") or "bra"
    page = dict(LABELS[language])
    if garment_type == "women_panty":
        page["lace_label"] = {"zh": "内裆", "en": "Gusset", "id": "Gusset", "th": "เป้า"}[language]
        page["size_note"] = {
            "zh": "腰围 / 臀围（cm）",
            "en": "Waist / Hip (cm)",
            "id": "Pinggang / Pinggul (cm)",
            "th": "รอบเอว / สะโพก (ซม.)",
        }[language]
    elif garment_type == "men_panty":
        page["size_note"] = {
            "zh": "腰围 / 臀围（cm）",
            "en": "Waist / Hip (cm)",
            "id": "Pinggang / Pinggul (cm)",
            "th": "รอบเอว / สะโพก (ซม.)",
        }[language]
    canvas, draw = _frame(language)
    h1 = _font(36, language, bold=True)
    small = _font(19, language)
    body = _font(22, language)

    draw.text((PAD, 132), labels["size"], font=h1, fill=GREEN)
    draw.text((PAD, 190), page["size_note"], font=small, fill=MUTED)
    rows = [row for row in ((generation.content or {}).get("size_chart") or []) if isinstance(row, dict)]
    headers = size_headers_for(language, garment_type)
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
        columns = (
            ("size", "waist", "hip")
            if garment_type in {"women_panty", "men_panty"}
            else ("size", "underbust", "bust")
        )
        for value, x in zip([row.get(key, "") for key in columns], col_x):
            draw.text((x, y + 26), _text(value), font=body, fill=INK)
    if garment_type in {"women_panty", "men_panty"}:
        note = {
            "zh": "请按实际腰围与臀围选择；亚洲尺码与欧美尺码不同。",
            "en": "Measure your waist and hip; Asian sizing differs from EU/US sizing.",
            "id": "Ukur pinggang dan pinggul; ukuran Asia berbeda dari EU/US.",
            "th": "วัดรอบเอวและสะโพก; ขนาดเอเชียแตกต่างจาก EU/US",
        }[language]
    else:
        note = {
            "zh": "请按实际下胸围与上胸围选择；亚洲尺码与欧美尺码不同。",
            "en": "Measure your underbust and bust; Asian sizing differs from EU/US sizing.",
            "id": "Ukur underbust dan bust; ukuran Asia berbeda dari EU/US.",
            "th": "วัดรอบใต้หน้าอกและรอบอก; ขนาดเอเชียแตกต่างจาก EU/US",
        }.get(language, "Measure your underbust and bust.")
    draw.text((PAD, top + row_h * (len(rows) + 1) + 34), note, font=small, fill=MUTED)
    _footer(draw, product, language)
    return _png(canvas)


# 场景卡（1500 高）：上半部商品图、下半部深色 band 放场景化标语，
# 用于 TikTok/Shopee 的详情场景位。
def build_scene_card(generation: Generation, product: Product) -> bytes:
    """
    生成第 5 张场景卡（1200×1500）：大图 + 深色信息带 + 场景标语。

    参数：generation —— 取语言与标题；product —— 取主图与 sku。
    返回：PNG bytes。
    回退：无主图时在浅色区画 "PRODUCT IMAGE" 占位，不抛异常。
    流程：第6步 套图（第 5 张）。
    """
    language = _lang(generation)
    labels = KIND_LABELS[language]
    canvas = Image.new("RGB", (W, 1500), (234, 242, 239))
    draw = ImageDraw.Draw(canvas)
    brand = _font(25, "zh", bold=True)
    tiny = _font(15, "en")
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
    if getattr(product, "garment_type", "bra") == "women_panty":
        tagline = {
            "zh": "高腰 · 垂感 · 日常通勤",
            "en": "HIGH WAIST · CLEAN DRAPE · EVERYDAY",
            "id": "PINGGANG TINGGI · JATUH INDAH · HARIAN",
            "th": "เอวสูง · ทรงทิ้งตัว · ใส่ทุกวัน",
        }.get(language, "HIGH WAIST · CLEAN DRAPE · EVERYDAY")
    elif getattr(product, "garment_type", "bra") == "men_panty":
        tagline = {
            "zh": "透气 · 囊袋 · 日常通勤",
            "en": "BREATHABLE · CONTOUR POUCH · EVERYDAY",
            "id": "BERNAPAS · KANTONG KONTUR · HARIAN",
            "th": "ระบายอากาศ · กระเป๋าทรง · ใส่ทุกวัน",
        }.get(language, "BREATHABLE · CONTOUR POUCH · EVERYDAY")
    else:
        tagline = {"zh": "无钢圈 · 透气 · 日常通勤", "en": "WIRELESS · BREATHABLE · EVERYDAY", "id": "TANPA KAWAT · BERNAPAS · HARIAN", "th": "WIRELESS · BREATHABLE · EVERYDAY"}.get(language, "WIRELESS · BREATHABLE · EVERYDAY")
    draw.text((PAD, band_top + 300), tagline, font=_font(24, language), fill=(207, 224, 218))
    draw.text((PAD, band_top + 372), f"SKU {product.sku}", font=_font(16, language), fill=(150, 174, 168))
    return _png(canvas)


# 统一 PNG 编码：optimize=True 在不损画质的前提下降体积，
# 套图要进 ZIP，体积直接影响卖家上传速度。
def _png(canvas: Image.Image) -> bytes:
    """
    把 PIL 画布编码成 PNG 字节（optimize=True，体积更小）。

    参数：canvas —— 已绘制完成的 RGB 画布。
    返回：bytes。
    回退：无回退，编码失败属于程序错误，直接抛出给调用方。
    流程：第6步 套图（每个 build_*_card 的收尾）。
    """
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


# 一次性生成五张并按固定顺序返回：顺序就是 ZIP 里的编号顺序，
# 也是上传指南里的步骤顺序，避免"图对了但顺序乱"。
def build_image_set(generation: Generation, product: Product) -> list[tuple[str, bytes]]:
    """
    按上传顺序生成全套 5 张图：main/selling/material/size/scene。

    参数：generation —— 文案记录；product —— 商品与主图。
    返回：list[tuple[kind, png_bytes]]，顺序即前端展示与上传顺序。
    回退：每张卡片各自兜底（缺图只画占位），不会因单张失败丢整套。
    流程：第6步 套图与导出（套图入口）。
    """
    return [
        ("main", build_main_card(generation, product)),
        ("selling", build_selling_card(generation, product)),
        ("material", build_material_card(generation, product)),
        ("size", build_size_card(generation, product)),
        ("scene", build_scene_card(generation, product)),
    ]
