"""详情长图合成：用 PIL 把一条 generation 排成 1200 宽的商品详情页。

【输入】generation（标题/卖点/描述/语言/平台）+ product（图片、属性、SKU）。
【输出】PNG 字节流（宽度固定 1200，高度按内容裁剪）。
【外部 API】无，全部本地绘制；只有商品主图从本地 storage 读取
        （http 图片不下载，避免导出时依赖网络）。
【失败回退】字体找不到 → load_default(size) 不崩；主图缺失/损坏 →
        该区域留白，其他区块照常；文案缺失 → 用 LABELS 里的占位句。
【六步位置】第 6 步「套图与导出」：详情页图片直接进 ZIP，
        也是商品详情页/图片预览的数据来源。
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.models import Generation, Product
from app.services.media import resolve_media_path as _media_path

# 版式常量：宽度 1200 是手机详情页常见的二倍图宽度；
# 所有边距、卡片颜色集中在这里，五个套图卡片也复用这套配色。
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

# 属性值离线翻译表：画布上没有模型可用，工艺/花边的中文值必须在这里
# 预先翻成目标语言，否则泰国站详情页会夹中文。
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
    # 女裤属性：详情页/套图共用这张离线翻译表。
    "高腰": {"en": "High waist", "id": "Pinggang tinggi", "th": "เอวสูง"},
    "中腰": {"en": "Mid waist", "id": "Pinggang sedang", "th": "เอวกลาง"},
    "低腰": {"en": "Low waist", "id": "Pinggang rendah", "th": "เอวต่ำ"},
    "修身": {"en": "Slim fit", "id": "Slim fit", "th": "ทรงสลิม"},
    "直筒": {"en": "Straight leg", "id": "Straight leg", "th": "ทรงตรง"},
    "阔腿": {"en": "Wide leg", "id": "Wide leg", "th": "ขากว้าง"},
    "锥形": {"en": "Tapered leg", "id": "Tapered leg", "th": "ทรงสอบ"},
    "无痕裁剪": {"en": "Seamless cut", "id": "Potongan seamless", "th": "ตัดไร้ตะเข็บ"},
    "包边": {"en": "Bound edges", "id": "Tepi dibalut", "th": "ขอบเย็บ"},
    "压线": {"en": "Topstitching", "id": "Jahitan hias", "th": "เดินเส้น"},
    "口袋": {"en": "Pockets", "id": "Saku", "th": "กระเป๋า"},
    "纯棉裆": {"en": "Cotton gusset", "id": "Gusset katun", "th": "เป้าฝ้าย"},
    "棉裆": {"en": "Cotton gusset", "id": "Gusset katun", "th": "เป้าฝ้าย"},
    # “其他”不是可核查工艺/裆布：长图与套图统一落到“看洗标”，不输出裸 Other。
    "其他": {"en": "See care label", "id": "Lihat label perawatan", "th": "ดูป้ายดูแล"},
    "网眼裆": {"en": "Mesh gusset", "id": "Gusset mesh", "th": "เป้าตาข่าย"},
    "无痕裆": {"en": "Seamless gusset", "id": "Gusset seamless", "th": "เป้าไร้ตะเข็บ"},
    "西装面料": {"en": "Suit fabric", "id": "Kain setelan", "th": "ผ้าสูท"},
    "牛仔": {"en": "Denim", "id": "Denim", "th": "เดนิม"},
    "通勤": {"en": "Office", "id": "Kantor", "th": "ออฟฟิศ"},
    "休闲": {"en": "Casual", "id": "Kasual", "th": "ลำลอง"},
    "运动": {"en": "Sporty", "id": "Sporty", "th": "กีฬา"},
    "度假": {"en": "Resort", "id": "Liburan", "th": "รีสอร์ต"},
    # 男裤属性：版型/前裆/居家场景。
    "平角裤": {"en": "Boxer briefs", "id": "Boxer brief", "th": "บ็อกเซอร์"},
    "三角裤": {"en": "Briefs", "id": "Celana dalam", "th": "กางเกงใน"},
    "宽松": {"en": "Loose fit", "id": "Longgar", "th": "ทรงหลวม"},
    "囊袋": {"en": "Contour pouch", "id": "Kantong kontur", "th": "กระเป๋าทรง"},
    "U凸": {"en": "U-convex pouch", "id": "Kantong U-convex", "th": "กระเป๋าทรง U"},
    "U凸立体": {"en": "3D contour pouch", "id": "Kantong kontur 3D", "th": "กระเป๋าทรง 3D"},
    "冰丝": {"en": "Ice-silk", "id": "Ice-silk", "th": "ไอซ์ซิลค์"},
    "莫代尔": {"en": "Modal", "id": "Modal", "th": "โมดัล"},
    "居家": {"en": "Loungewear", "id": "Santai di rumah", "th": "ใส่ในบ้าน"},
}

# 尺码表列名（尺码/下胸围/上胸围/建议体重）的四语版本。
SIZE_HEADERS: dict[str, list[str]] = {
    "zh": ["尺码", "下胸围", "上胸围"],
    "en": ["Size", "Underbust", "Bust"],
    "id": ["Ukuran", "Underbust", "Bust"],
    "th": ["ขนาด", "รอบใต้หน้าอก", "รอบอก"],
}
WOMEN_SIZE_HEADERS: dict[str, list[str]] = {
    "zh": ["尺码", "腰围", "臀围"],
    "en": ["Size", "Waist", "Hip"],
    "id": ["Ukuran", "Pinggang", "Pinggul"],
    "th": ["ขนาด", "รอบเอว", "สะโพก"],
}


def size_headers_for(language: str, garment_type: str = "bra") -> list[str]:
    """按品类返回尺码表列名；未知语言/品类安全回退。"""
    table = (
        WOMEN_SIZE_HEADERS
        if garment_type in {"women_panty", "men_panty"}
        else SIZE_HEADERS
    )
    return table.get(language, table["en"])

# 各版块标题与提示的多语字典：文案缺失时也靠它保证页面不出现空洞。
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


# 任意值转字符串并去空白：attributes 里可能是 None/数字/列表，
# 绘制前统一成 str 能避免后面每处都判类型。
def _text(value: Any) -> str:
    """
    把可空值转成绘图用字符串（None/空白统一成空串）。

    参数：value —— 任意标量。
    返回：str，去首尾空白。
    回退：不抛异常，None 返回 ""。
    流程：第6步 详情长图（所有文字绘制的入口）。
    """
    return ("" if value is None else str(value)).replace("｜", "|")


# 字体选择策略：泰文必须用专门字体（Sukhumvit/Noto Thai），
# 中文用苹方/文泉驿，粗体按文件名区分；候选表同时覆盖 macOS 与 Linux。
# 都找不到时 load_default(size)——宁可字丑也不能让整张图生成失败。
def _font(size: int, language: str, bold: bool = False) -> ImageFont.FreeTypeFont:
    """
    按语言挑选 TrueType 字体，找不到就退回 Pillow 内置字体。

    参数：size —— 字号；language —— zh/en/id/th，决定候选字体表；bold —— 是否粗体。
    返回：FreeTypeFont 实例。
    回退：候选字体路径都不存在时用 ImageFont.load_default(size)（旧版 Pillow 无 size 参数
          再降一级），宁可字丑也不让整张图 500。
    流程：第6步 详情长图 / 套图。
    """
    if language == "th":
        # TLWG Loma 同时覆盖泰文和拉丁字母；不用 Noto Sans Thai 单独渲染整段，
        # 因为它没有拉丁字形，会把 SKU/数字/英文卖点画成方框叉号。
        candidates = [
            "/usr/share/fonts/truetype/tlwg/Loma-Bold.ttf",
            "/usr/share/fonts/truetype/tlwg/Loma.ttf",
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


# 断行分两种：中文/泰文没有空格，按字符逐个量宽；
# 英文按空格切词；都用 textlength 实际量宽而不是估算，
# 否则泰文（字符宽度差异大）会溢出卡片。
def _wrap(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    language: str,
) -> list[str]:
    """
    按像素宽度断行：中文按字断，英文/印尼文按词断。

    参数：draw —— 画布；text —— 原文；font —— 字体；max_width —— 行宽上限；
          language —— 决定断行策略。
    返回：list[str]，已断好的行。
    回退：不抛异常，超长单词直接按字符硬切。
    流程：第6步 详情长图 / 套图。
    """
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


# 逐行绘制并返回下一行 y：调用方只关心"画完还剩多少空间"。
def _draw_lines(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    x: int,
    y: int,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    line_height: int,
) -> int:
    """
    逐行绘制文本并返回下一块的起始纵坐标。

    参数：draw —— 画布；lines —— 行列表；x/y —— 起点；font/fill —— 字体与颜色；
          line_height —— 行高。
    返回：int，最后一行之后的 y（便于继续排版）。
    回退：不抛异常，空列表原样返回 y。
    流程：第6步 详情长图 / 套图。
    """
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_height
    return y


# 主图按 contain 装进 900×700 的白底画布：不裁切（保住整件商品），
# 透明 PNG 先铺白再转 RGB，否则贴到画布上会发黑。
def _load_product_image(product: Product) -> Image.Image | None:
    """
    读取商品主图并转成可粘贴的 RGB 图。

    参数：product —— 商品（读 image_url）。
    返回：Image 或 None。
    回退：路径解析失败、OSError/ValueError 一律 None，调用方改画占位。
    流程：第6步 详情长图。
    """
    path = _media_path(product.image_url)
    if not path:
        return None
    try:
        image = Image.open(path)
        return ImageOps.contain(image.convert("RGBA"), (900, 700), Image.LANCZOS)
    except (OSError, ValueError):
        return None


# 胶囊标签：画圆角矩形 + 文字，返回宽度，方便同一行继续排下一个标签。
def _pill(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, font: ImageFont.FreeTypeFont) -> int:
    """
    画一个圆角标签块（如"面料""尺码"小标题），返回下一个标签的 x。

    参数：draw —— 画布；x/y —— 左上角；text —— 标签文字；font —— 字体。
    返回：int，标签右侧 + 间距后的 x。
    回退：不抛异常，空文本也会占位。
    流程：第6步 详情长图（分区小标题）。
    """
    width = int(draw.textlength(text, font=font)) + 28
    draw.rounded_rectangle((x, y, x + width, y + 38), radius=19, fill=(234, 244, 240))
    draw.text((x + 14, y + 9), text, font=font, fill=GREEN)
    return width


# 排版流程：先建 1200×4200 的大画布（内容再长也不至于被裁），
# 从上到下依次画 品牌头 → 主图 → 标题（≤3 行）→ 描述首句（≤4 行）
# → why 三张编号卡 → 面料/工艺/花边 → 尺码表 → 洗护卡 → 页脚。
# 最后 crop 到 y+24：先给足高度再裁，比"先算高度再画"少一轮测量，
# 代价是极长内容会被截断——文案在生成阶段已被限制长度。
def build_detail_page(generation: Generation, product: Product) -> bytes:
    """
    合成详情长图：页眉大图 → 卖点 → 面料 → 尺码表 → 洗护 → 页脚。

    参数：generation —— 取语言与文案；product —— 取主图与属性。
    返回：PNG bytes。
    回退：先建 1200×4200 大画布，画完按实际高度 crop，省一轮"先测高"；缺图/缺字段
          只画占位，不抛异常。
    流程：第6步 套图与导出（导出 ZIP 里的 long-image.png）。
    """
    content = generation.content or {}
    language = generation.language if generation.language in LABELS else "en"
    garment_type = getattr(product, "garment_type", "bra") or "bra"
    labels = dict(LABELS[language])
    if garment_type in {"women_panty", "men_panty"}:
        # 裤装第三行事实是内裆/前裆，不是花边；尺码提示换成腰围/臀围。
        if garment_type == "men_panty":
            labels["lace_label"] = {
                "zh": "囊袋/内裆",
                "en": "Pouch",
                "id": "Kantong",
                "th": "กระเป๋า",
            }[language]
        else:
            labels["lace_label"] = {
                "zh": "内裆",
                "en": "Gusset",
                "id": "Gusset",
                "th": "เป้า",
            }[language]
        labels["size_note"] = {
            "zh": "腰围 / 臀围（cm）",
            "en": "Waist / Hip (cm)",
            "id": "Pinggang / Pinggul (cm)",
            "th": "รอบเอว / สะโพก (ซม.)",
        }[language]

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
        (
            labels["lace_label"],
            _localized(
                _attr(
                    product,
                    "gusset"
                    if garment_type in {"women_panty", "men_panty"}
                    else "lace",
                ),
                language,
            ),
        ),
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
    headers = size_headers_for(language, garment_type)
    col_x = [PAD + 28, PAD + 330, PAD + 640]
    draw.rectangle((PAD, table_top, W - PAD, table_top + row_h), fill=GREEN)
    for label, x in zip(headers, col_x):
        draw.text((x, table_top + 14), label, font=small_font, fill=CARD)
    for index, row in enumerate(rows, start=1):
        row_y = table_top + index * row_h
        if index % 2 == 0:
            draw.rectangle((PAD, row_y, W - PAD, row_y + row_h), fill=SOFT)
        columns = (
            ("size", "waist", "hip")
            if garment_type in {"women_panty", "men_panty"}
            else ("size", "underbust", "bust")
        )
        for value, x in zip([row.get(key, "") for key in columns], col_x):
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


# 属性值本地化：命中翻译表用译名，未命中原样返回（中文至少能看懂）。
def _localized(value: str, language: str) -> str:
    """
    从多语言字典里取当前语言的文案，缺失时回落中文/英文。

    参数：value —— dict[语言, 文案] 或字符串；language —— 当前语言。
    返回：str。
    回退：不抛异常，未知语言优先 zh 再 en，最后空串。
    流程：第6步 详情长图（分区标题/说明）。
    """
    if not value:
        return value
    if value in {"其他", "Other", "other", "OTHER"}:
        return {
            "zh": "以洗标为准",
            "en": "See care label",
            "id": "Lihat label perawatan",
            "th": "ดูป้ายดูแล",
        }.get(language, "See care label")
    if language == "zh":
        return value
    return ATTR_I18N.get(value, {}).get(language, value)


# 统一读取 attributes.items[key].value，列表类型转成 " / " 连接的字符串。
def _attr(product: Product, key: str) -> str:
    """
    读取商品 8 项属性里的某一项值。

    参数：product —— 商品；key —— 属性键。
    返回：str，已去空白；缺失返回空串。
    回退：不抛异常，兼容 attributes 为空/格式异常。
    流程：第6步 详情长图（面料、洗护等分区取数）。
    """
    attributes = product.attributes or {}
    items = attributes.get("items", {}) if isinstance(attributes, dict) else {}
    item = items.get(key)
    if not isinstance(item, dict):
        return ""
    value = item.get("value")
    if isinstance(value, list):
        return " / ".join(str(part) for part in value)
    return _text(value)
