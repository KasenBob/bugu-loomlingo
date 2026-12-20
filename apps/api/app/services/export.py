"""导出 ZIP：把文案、尺码表、合规报告、图片和上传指南打成可直接上传的包。

【输入】generation + product，可选的 images 列表与已生成的详情页 PNG。
【输出】(zip 字节流, 文件名)，文件名含 SKU/平台/语言/版本，便于卖家区分版本。
【外部 API】无；全程本地组装，不依赖网络。
【失败回退】主图缺失 → 跳过合成场景图；详情页生成失败（OSError/ValueError）
        → 跳过该附件；任何单个附件失败都不让整包 500，
        卖家至少要能拿到文案和已有图片。
【六步位置】第 6 步「套图与导出」的终点：导出成功即视为流程完成，
        包内 manifest.json 记录本次导出的全部元数据。
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app.models import Generation, Product
from app.services.compliance_llm import assess_compliance
from app.services.detail_page import build_detail_page
from app.services.media import resolve_media_path as _media_path


# JSON 序列化：ensure_ascii=False 保留中文（卖家要能直接读），
# default=str 兜住 datetime 等非标准类型，避免 manifest 生成失败。
def _json_bytes(value: Any) -> bytes:
    """
    把 Python 对象序列化成 UTF-8 JSON 字节（中文不转义，便于人读）。

    参数：value —— 可 JSON 化的对象。
    返回：bytes，缩进 2 空格。
    回退：不可序列化对象会抛 TypeError（属程序错误，导出前就被发现）。
    流程：第6步 导出 ZIP（manifest/attributes/合规报告）。
    """
    return json.dumps(value, ensure_ascii=False, indent=2, default=str).encode("utf-8")


# 任意值转字符串：attributes 里可能是列表/数字，写进 Markdown 前统一形态。
def _text(value: Any) -> str:
    """
    把可空值转成写文件用的字符串。

    参数：value —— 任意标量。
    返回：str，None/空白返回 ""。
    回退：不抛异常。
    流程：第6步 导出 ZIP。
    """
    return "" if value is None else str(value)


def _shown(value: Any) -> str:
    """空值统一显示“未提供”，避免 listing 里出现 None/空白让人误以为已填。"""
    text = _text(value).strip()
    return text if text else "未提供"


def _json_shown(value: Any) -> str:
    """JSON 字段（价格历史/活动）转单行文本；空值显示“未提供”。"""
    if value is None or value == [] or value == {}:
        return "未提供"
    return json.dumps(value, ensure_ascii=False, default=str)


def _seller_profile_lines(product: Product) -> list[str]:
    """卖家联系信息 + 原产地 + 价格/活动；只在 listing 文档输出，不写进文案字段。"""
    return [
        "Contact person: " + _shown(getattr(product, "contact_name", None)),
        "Email: " + _shown(getattr(product, "contact_email", None)),
        "Phone: " + _shown(getattr(product, "contact_phone", None)),
        "Address: " + _shown(getattr(product, "contact_address", None)),
        "Response time: " + _shown(getattr(product, "response_time", None)),
        "Origin country: " + _shown(getattr(product, "origin_country", None)),
        "Imported goods: " + _shown(getattr(product, "imported_goods", None)),
        "Price: " + _shown(getattr(product, "price", None)),
        "Sale price: " + _shown(getattr(product, "sale_price", None)),
        "Shipping fee: " + _shown(getattr(product, "shipping_fee", None)),
        "Tax: " + _shown(getattr(product, "tax", None)),
        "Currency: " + _shown(getattr(product, "currency", None)),
        "Market reference price: " + _shown(getattr(product, "market_reference_price", None)),
        "Price history: " + _json_shown(getattr(product, "price_history", None)),
        "Activity record: " + _json_shown(getattr(product, "activity_record", None)),
    ]


# 人可读的 listing 文档：头部是商品与版本元信息（SKU/平台/语言/版本/
# 模型/生成时间），正文是可复制的标题/卖点/描述/关键词，
# 再附尺码表、成分洗护、知识来源、合规汇总和"发布前人工复核"声明。
# 写法刻意贴近平台后台的字段顺序，卖家可以照着一条条粘贴。
def _listing_markdown(product: Product, generation: Generation, report: dict[str, Any]) -> str:
    """
    把文案与合规结论排版成上架用的 Markdown 清单。

    参数：product —— 商品；generation —— 文案版本；report —— 合规报告。
    返回：str。
    回退：不抛异常，缺字段留空行。
    流程：第6步 导出 ZIP（listing.md）。
    """
    content = generation.content or {}
    garment_type = getattr(product, "garment_type", "bra") or "bra"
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
        "## Seller contact",
        "",
        *[f"- {line}" for line in _seller_profile_lines(product)[:5]],
        "",
        "## Origin & pricing",
        "",
        *[f"- {line}" for line in _seller_profile_lines(product)[5:]],
        "",
        "## Size chart (cm)",
        "",
        *(
            [
                "| Size | Waist | Hip |",
                "| --- | --- | --- |",
                *[
                    f"| {_text(row.get('size'))} | {_text(row.get('waist'))} | {_text(row.get('hip'))} |"
                    for row in size_chart
                    if isinstance(row, dict)
                ],
            ]
            if garment_type in {"women_panty", "men_panty"}
            else [
                "| Size | Underbust | Bust |",
                "| --- | --- | --- |",
                *[
                    f"| {_text(row.get('size'))} | {_text(row.get('underbust'))} | {_text(row.get('bust'))} |"
                    for row in size_chart
                    if isinstance(row, dict)
                ],
            ]
        ),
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
        f"- Warnings: {len(report.get('warnings') or [])}（warn 不阻断导出）",
        "",
        "> 本文件由布谷织译生成，当前为 Mock 内容；上架前请人工复核平台规则与图片授权。",
        "",
    ]
    return "\n".join(lines)


# 纯文本版：部分平台粘贴框不接受 Markdown 语法，去掉 #/* 后更好复制。
def _listing_text(product: Product, generation: Generation) -> str:
    """
    把文案排成纯文本，方便直接粘贴到平台后台。

    参数：product —— 商品；generation —— 文案版本。
    返回：str。
    回退：不抛异常，缺字段留空行。
    流程：第6步 导出 ZIP（listing.txt）。
    """
    content = generation.content or {}
    garment_type = getattr(product, "garment_type", "bra") or "bra"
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
        *(
            [
                f"{_text(row.get('size'))}: waist {_text(row.get('waist'))}, hip {_text(row.get('hip'))}"
                for row in size_chart
                if isinstance(row, dict)
            ]
            if garment_type in {"women_panty", "men_panty"}
            else [
                f"{_text(row.get('size'))}: underbust {_text(row.get('underbust'))}, bust {_text(row.get('bust'))}"
                for row in size_chart
                if isinstance(row, dict)
            ]
        ),
        "",
        "Seller contact:",
        *[line for line in _seller_profile_lines(product)[:5]],
        "",
        "Origin & pricing:",
        *[line for line in _seller_profile_lines(product)[5:]],
        "",
        f"Fabric: {_text(content.get('fabric'))}",
        f"Care: {_text(content.get('care'))}",
        "",
        f"SKU: {product.sku}",
        "",
    ]
    return "\n".join(lines)


# 尺码表 CSV 用 utf-8-sig：带 BOM 才能让 Excel（尤其 Windows 中文版）
# 正确识别中文表头，否则会是乱码。
def _size_chart_csv(
    content: dict[str, Any], garment_type: str = "bra"
) -> bytes:
    """
    把尺码表转成 CSV 字节（带 UTF-8 BOM，Excel 打开不乱码）。

    参数：content —— 生成内容里的 size_chart。
    返回：bytes。
    回退：无尺码表时输出仅表头的 CSV。
    流程：第6步 导出 ZIP（size_chart.csv）。
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    if garment_type in {"women_panty", "men_panty"}:
        writer.writerow(["size", "waist_cm", "hip_cm"])
    else:
        writer.writerow(["size", "underbust_cm", "bust_cm"])
    for row in content.get("size_chart") or []:
        if isinstance(row, dict):
            if garment_type in {"women_panty", "men_panty"}:
                writer.writerow(
                    [row.get("size", ""), row.get("waist", ""), row.get("hip", "")]
                )
            else:
                writer.writerow(
                    [
                        row.get("size", ""),
                        row.get("underbust", ""),
                        row.get("bust", ""),
                    ]
                )
    return buffer.getvalue().encode("utf-8-sig")


# 读主图并返回 (字节, 扩展名)：只允许 png/jpg/jpeg/webp 四种
# （PIL 可解码且平台支持）；不存在或格式不对返回 None，由调用方跳过。
def _load_main_image(product: Product) -> tuple[bytes, str] | None:
    """
    读取商品主图字节与后缀，并只放行常见图片格式。

    参数：product —— 商品（读 image_url）。
    返回：(bytes, 后缀) 或 None。
    回退：路径不存在、后缀不在 jpg/jpeg/png/webp 白名单都返回 None。
    流程：第6步 导出 ZIP（主图与场景合成）。
    """
    path = _media_path(product.image_url)
    if not path:
        return None
    suffix = path.suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
        return None
    return path.read_bytes(), suffix


# 合成 1200×1600 场景图：椭圆浅色背景 + 深色底栏 + 金色分割线 +
# 白色圆角卡托住商品主图 + 一句标语。目的是让没有拍摄条件的工厂
# 也能拿到一张"像样"的场景图；字体加载失败时回退默认字体不中断。
def _compose_scene(main_bytes: bytes) -> bytes | None:
    """
    用主图合成一张 1200×1600 的影棚场景图（无模特、纯程序绘制）。

    参数：main_bytes —— 商品主图字节。
    返回：PNG bytes；解码失败返回 None。
    回退：不抛异常，合成失败只是少一张图；底部注明"程序合成示意"。
    流程：第6步 导出 ZIP（images/scene.png）。
    """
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




# 上传指南是给学生看的"下一步怎么用"：包内每个文件干什么、
# 9 步上传顺序（主图→套图→详情页→文案→尺码→合规声明）、
# 三个平台的后台入口以及常见 FAQ。长文本写死在这里，
# 因为 ZIP 里放链接最容易被忽略。
def _upload_guide(product: Product, generation: Generation, report: dict[str, Any]) -> str:
    """
    生成 9 步上传指南：每个文件传哪个后台字段、按什么顺序传。

    参数：product —— 商品；generation —— 文案版本；report —— 合规结论。
    返回：str（Markdown）。
    回退：不抛异常，缺数据时对应步骤给通用说明。
    流程：第6步 导出 ZIP（upload-guide.md）。
    """
    platform = generation.platform
    language = generation.language
    is_women = getattr(product, "garment_type", "bra") == "women_panty"
    is_men = getattr(product, "garment_type", "bra") == "men_panty"
    is_pants = is_women or is_men
    size_line = (
        "按 `S/M/L/XL` 逐行填腰围、臀围（cm）。"
        if is_pants
        else "按 `S/M/L/XL` 逐行填下胸围、上胸围（cm）。"
    )
    attr_line = (
        "品类、腰型、版型、面料、工艺、风格、囊袋/内裆、卖点。"
        if is_men
        else "品类、腰型、版型、面料、工艺、风格、内裆、卖点。"
        if is_women
        else "品类、杯型、肩带、花边、面料、工艺、风格、卖点。"
    )
    title_tip = (
        "品类 + 腰型/版型 + 核心卖点 + 适用场景"
        if is_pants
        else "品类 + 杯型 + 核心卖点 + 适用场景"
    )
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
| `images/long-image.png` | 详情长图 | 商品详情描述区/长图模块 |
| `images/scene.png` | 程序合成的场景图 | 商品副图/场景图位；如平台要求实拍，请替换 |
| `images/set/*` | 套图（主图/卖点/材质/尺码/场景） | 商品副图，按文件名顺序上传 |
| `manifest.json` | 本次导出的元数据 | 不上传；技术留档 |

## 二、推荐上传顺序

1. **先看合规报告**：确认 `compliance_report.json` 里 `export_allowed` 为 `true`；有 `high` 必须先回系统修，`warn` 按提示人工复核后仍可导出。
2. **传主图**：`images/main.*` 放第 1 张；平台一般要求 1:1 或 3:4，白底/浅底，主体完整。
3. **传副图/套图**：`images/set/01-*` 到 `05-*` 按顺序传；`images/scene.png` 可放最后一张。
4. **填标题与卖点**：从 `listing.txt` 复制标题、5 条卖点；不要一次把整段描述塞进标题。
5. **填描述**：复制 `listing.txt` 的 Description；如平台限制字数，优先保留前三段和尺码提示。
6. **填尺码表**：优先导入 `size_chart.csv`；不能导入就{size_line}
7. **填属性**：按 `attributes.json` 填{attr_line}
8. **传详情长图**：`images/long-image.png` 放详情区；若平台限制高度，可切成 2–3 段上传。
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

- **标题太长**：先删修饰词，保留“{title_tip}”。
- **尺码表导入失败**：用 `size_chart.csv` 的列名对照平台模板改表头，再导入。
- **详情长图太高**：按 2–3 段切，文件名加 `-1/-2/-3` 后按顺序上传。
- **平台说图片不规范**：优先换回 `images/main.*` 原图；合成场景图只作辅助。
- **成分/原产地被驳回**：以洗标、检测报告、备案资料为准，不要用 AI 猜。

> 本教程由布谷织译生成，平台后台字段会变；上传前以平台当前页面为准。
"""


# 套图专用简版说明：只有五张图时也要告诉卖家哪张放第几位。
def _image_set_guide(product: Product) -> str:
    """
    生成套图包的上传顺序与平台注意事项。

    参数：product —— 商品（取 sku 用于命名说明）。
    返回：str（Markdown）。
    回退：不抛异常。
    流程：第6步 导出 ZIP（套图包的 upload-guide.md）。
    """
    return f"""# 布谷织译 · 套图上传教程

本套图对应：**{product.title}**（SKU: {product.sku}）

## 文件顺序

1. `images/00-main.*`：原样衣主图，放商品第 1 张。
2. `images/01-*` ~ `05-*`：套图，按文件名顺序放副图；顺序与系统里拖动后的顺序一致。
3. `images/long-image.png`：详情长图，放详情描述区。
4. `manifest.json`：文件清单，不上传。

## 上传建议

- 主图用 1:1 或 3:4，主体完整、背景干净。
- 卖点图/材质图/尺码图/场景图按 01→05 顺序上传，不要打乱。
- 平台限制副图数量时，优先保留主图、卖点图、尺码图、场景图。
- 合成场景图如平台要求实拍，请替换为有授权的实拍图。
- 上传前确认图片版权/模特授权；不要上传无水印但无授权的图片。

> 平台后台字段会变，上传前以平台当前页面为准。
"""


# 轻量包：只放套图、详情页、上传指南、README 和 manifest。
# 适合只想拿图去发的场景；文件名用 safe_sku，避免中文/空格进 ZIP 名。
def build_image_set_export(
    product: Product, images: list[Any], detail_png: bytes | None = None
) -> tuple[bytes, str]:
    """
    把主图、套图与详情长图打成"套图素材包"ZIP。

    参数：product —— 商品；images —— 图片行列表；detail_png —— 可选详情长图字节。
    返回：(zip_bytes, 文件名)；文件名带清洗后的 SKU。
    回退：单张图读不到就跳过；全部缺失仍出包（含 guide 与 manifest），不抛异常。
    流程：第6步 导出（套图素材下载）。
    """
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
        files["images/long-image.png"] = detail_png
    files["upload-guide.md"] = _image_set_guide(product).encode("utf-8")
    files["README.txt"] = (
        "布谷织译 · 套图素材包\n"
        "========================\n\n"
        "- images/00-main.*：样衣主图\n"
        "- images/01-*：套图（生成图在前，自定义图在后）\n"
        "- images/long-image.png：详情长图（如有）\n"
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


# 完整包：listing.md/txt、size_chart.csv、attributes.json、
# compliance_report.json（优先复用版本上已保存的合规快照；缺省时用同一
# assess_compliance 引擎补算，不再走另一套本地 check_listing）、
# images/main、images/scene（合成图，失败则跳过）、long-image.png
# （优先用传入的，避免重复生成）、images/set/*、upload-guide.md、README.txt、
# manifest.json（记录商品/版本/合规/文件清单，便于排查"包里到底有什么"）。
def build_export(
    generation: Generation,
    product: Product,
    images: list[Any] | None = None,
    detail_png: bytes | None = None,
    report: dict[str, Any] | None = None,
) -> tuple[bytes, str]:
    """
    把文案、合规报告、属性、尺码表与图片打成完整"出海素材包"ZIP。

    参数：generation —— 文案版本；product —— 商品；images —— 可选套图行；
          detail_png —— 可选已生成详情长图（缺省时现场合成）；
          report —— 路由已算好的合规报告（导出闸门同源）；缺省时优先读取
          generation.compliance_report，再没有才用同一 assess_compliance 补算。
    返回：(zip_bytes, 文件名)，文件名含 SKU/平台/语言/版本。
    回退：场景图/详情页合成失败只是少文件；图片缺失跳过；始终附带
          upload-guide 与 manifest，不抛业务异常。
    流程：第6步 导出（主下载入口）。
    """
    content = generation.content or {}
    if report is None:
        saved_report = getattr(generation, "compliance_report", None)
        report = (
            saved_report
            if isinstance(saved_report, dict)
            else assess_compliance(generation)
        )
    files: dict[str, bytes] = {}

    files["listing.md"] = _listing_markdown(product, generation, report).encode("utf-8")
    files["listing.txt"] = _listing_text(product, generation).encode("utf-8")
    files["size_chart.csv"] = _size_chart_csv(
        content, getattr(product, "garment_type", "bra") or "bra"
    )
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
        files["images/long-image.png"] = detail_png
    else:
        try:
            files["images/long-image.png"] = build_detail_page(generation, product)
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
        "- images/long-image.png：图文详情页长图（如有原图）\n"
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
            # 合规 2.0：warn 列表不阻断导出；平台字段仅为平台参考，reference_only=true。
            "warnings": report.get("warnings", []),
            "reference_only": report.get("reference_only", True),
            # t84：TikTok 平台层与人工复核 warning 一并写进 manifest；
            # 下载方不打开合规报告也能看到“哪些是自动判定、哪些需人工”。
            "platform": report.get("platform"),
            "platform_score": report.get("platform_score"),
            "platform_export_allowed": report.get("platform_export_allowed"),
            "platform_error": report.get("platform_error"),
            "platform_fallback": report.get("platform_fallback", False),
            "platform_checks": report.get("platform_checks", []),
            "platform_blocking_skipped": report.get(
                "platform_blocking_skipped", []
            ),
            "platform_skipped": report.get("platform_skipped", 0),
            "manual_review_required": report.get("manual_review_required", False),
            "manual_fields": report.get("manual_fields", []),
            "manual_review_rule_ids": report.get("manual_review_rule_ids", []),
            "manual_review_warning": report.get("manual_review_warning"),
            # t89：人工确认记录与总标记；合规 2.0 起只作平台参考，不阻断导出。
            "manual_reviews": report.get("manual_reviews", []),
            "manual_review_confirmed": report.get("manual_review_confirmed", False),
            "manual_review_pending_rule_ids": report.get(
                "manual_review_pending_rule_ids", []
            ),
            "rules_skipped": report.get("rules_skipped", []),
            "rules_skipped_details": report.get("rules_skipped_details", []),
            "rules_applied": report.get("rules_applied", []),
            "rule_sources": report.get("rule_sources", []),
            "market_region": report.get("market_region", "GLOBAL"),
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
