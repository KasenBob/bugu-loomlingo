"""文案编排层：模板优先 + DeepSeek 增强的 listing 生成。

【输入】product（attributes.items 里的 8 个属性与 size_chart）、
        platform（tiktok/shopee/lazada）、language（en/id/th）、
        variant（stable/social/promo）、可选 db（用于 RAG 检索）。
【输出】listing dict：title / bullets[] / description / keywords[] /
        size_chart[] / fabric / care / scores / variant_previews /
        sources / rag / model / mock / usage / latency_ms / cost /
        fallback_reason。
【外部 API】不直接发请求，模型调用统一走 llm.generate_copy；
        检索走 retrieval.retrieve_for_product。
【失败回退】先无条件生成一份完整模板（_template_listing），
        再尝试用模型覆盖文案字段：没 Key、mode=template、模型异常
        都保留模板并把 model 标成 "... (fallback)"、mock=True、
        fallback_reason 记录原因——模板永远可用，第 3 步不会卡死。
【六步位置】第 3 步「生成内容」；产物供第 4 步合规、第 5 步文案确认、
        第 6 步套图/详情页/导出 ZIP 复用。
"""

from __future__ import annotations

import re
from typing import Any

from app.config import get_settings
from app.models import Product
from app.services.annotation import contains_bra_terms
from app.services.llm import generate_copy

# 中文展示名：前端下拉框、导出报告、详情页页脚都用它，
# 避免各页面各自写一份平台名。
PLATFORM_LABELS = {"tiktok": "TikTok Shop", "shopee": "Shopee", "lazada": "Lazada"}
LANGUAGE_LABELS = {
    "en": "English",
    "id": "Bahasa Indonesia",
    "th": "ภาษาไทย",
    "zh": "中文原版",
}
# 版本中文名（稳健/种草/促销）：传给提示词做语气约束，也用于前端标签。
VARIANT_LABELS = {"stable": "稳健版", "social": "种草版", "promo": "促销版"}

# 三个版本的人设与四个维度评分（完整度/可读性/关键词/文化适配）。
# 评分是产品定义的展示指标，不是模型算出来的，所以写死在常量里；
# 前端据此画版本对比卡，学生也能看懂"为什么种草版关键词更高"。
VARIANT_META: dict[str, dict[str, Any]] = {
    "stable": {
        "name": "稳健版",
        "tag": "平台友好",
        "note": "功能点清晰，合规风险最低；适合作为主推版本。",
        "scores": {"comp": 96, "read": 88, "kw": 90, "culture": 92},
    },
    "social": {
        "name": "种草版",
        "tag": "TikTok 口播",
        "note": "第一人称、场景先行；可读性最好，但需要控制夸张表达。",
        "scores": {"comp": 88, "read": 95, "kw": 86, "culture": 94},
    },
    "promo": {
        "name": "促销版",
        "tag": "转化优先",
        "note": "限时+从众，转化强；但 Best Seller / 30% Off 可能触发绝对化与促销规则。",
        "scores": {"comp": 72, "read": 90, "kw": 94, "culture": 80},
    },
}

# 离线翻译词典：没有模型 Key 时（模板模式）也能输出像样的英/印尼/泰文案。
# 命中不了的值统一回落到各语言的"其他"，保证模板永不出现中文漏翻。
CATEGORY = {
    "文胸": {"en": "Seamless Support Bra", "id": "Bra Seamless Support", "th": "บราไร้โครง"},
    "内裤": {"en": "Seamless Brief", "id": "Celana Seamless", "th": "กางเกงในไร้ตะเข็บ"},
    "女裤": {"en": "Women's Brief", "id": "Celana Dalam Wanita", "th": "กางเกงในสตรี"},
    "男裤": {"en": "Men's Underwear", "id": "Celana Dalam Pria", "th": "กางเกงในบุรุษ"},
}

# 女裤专用词典。所有词都围绕腰型/版型/面料/工艺/内裆，
# 刻意不放 cup/strap/lace/bust，避免文案模板把文胸词带进女裤。
WAIST_TYPE = {
    "高腰": {"en": "high waist", "id": "pinggang tinggi", "th": "เอวสูง"},
    "中腰": {"en": "mid waist", "id": "pinggang sedang", "th": "เอวกลาง"},
    "低腰": {"en": "low waist", "id": "pinggang rendah", "th": "เอวต่ำ"},
}
FIT = {
    "三角裤": {"en": "brief", "id": "celana dalam", "th": "ทรงกางเกงใน"},
    "平角裤": {"en": "boyshort", "id": "boyshort", "th": "ทรงบอกเซอร์"},
    "丁字裤": {"en": "thong", "id": "thong", "th": "ทรงท็อง"},
    "修身": {"en": "slim fit", "id": "slim fit", "th": "ทรงสลิม"},
    "直筒": {"en": "straight leg", "id": "straight leg", "th": "ทรงตรง"},
    "阔腿": {"en": "wide leg", "id": "wide leg", "th": "ขากว้าง"},
    "锥形": {"en": "tapered leg", "id": "tapered leg", "th": "ทรงสอบ"},
}
CRAFT_W = {
    "无痕裁剪": {"en": "seamless-cut edges", "id": "potongan seamless", "th": "ตัดไร้ตะเข็บ"},
    "蕾丝拼接": {"en": "lace panels", "id": "panel renda", "th": "ต่อลูกไม้"},
    "包边": {"en": "bound edges", "id": "tepi dibalut", "th": "ขอบเย็บ"},
    "压线": {"en": "topstitching", "id": "jahitan hias", "th": "เดินเส้น"},
    "口袋": {"en": "pockets", "id": "saku", "th": "กระเป๋า"},
    # “其他”不是可核查工艺：不要输出裸 Other，也不虚构具体做法。
    "其他": {
        "en": "finish as per care label",
        "id": "finish sesuai label perawatan",
        "th": "งานตัดเย็บตามป้ายดูแล",
        "zh": "其他工艺，以洗标为准",
    },
}
STYLE_W = {
    "通勤": {"en": "office-ready", "id": "siap kantor", "th": "ใส่ออฟฟิศ"},
    "休闲": {"en": "everyday casual", "id": "kasual", "th": "ลำลอง"},
    "运动": {"en": "sporty", "id": "sporty", "th": "กีฬา"},
    "度假": {"en": "resort", "id": "liburan", "th": "รีสอร์ต"},
}
GUSSET = {
    "纯棉裆": {"en": "cotton gusset", "id": "gusset katun", "th": "เป้าฝ้าย"},
    "棉裆": {"en": "cotton gusset", "id": "gusset katun", "th": "เป้าฝ้าย"},
    "网眼裆": {"en": "mesh gusset", "id": "gusset mesh", "th": "เป้าตาข่าย"},
    "无痕裆": {"en": "seamless gusset", "id": "gusset seamless", "th": "เป้าไร้ตะเข็บ"},
    "其他": {
        "en": "gusset as per care label",
        "id": "gusset sesuai label perawatan",
        "th": "เป้าตามป้ายดูแล",
        "zh": "其他裆布，以洗标为准",
    },
}
SELLING_W = {
    "不勒": {"en": "no digging", "id": "tidak menekan", "th": "ไม่รัด"},
    "透气": {"en": "breathable", "id": "bernapas", "th": "ระบายอากาศ"},
    "无痕": {"en": "invisible", "id": "tidak terlihat", "th": "เนียนไร้รอย"},
    "垂感": {"en": "clean drape", "id": "jatuh indah", "th": "ทรงทิ้งตัว"},
    "舒适": {"en": "all-day comfort", "id": "nyaman sepanjang hari", "th": "สบายทั้งวัน"},
    "百搭": {"en": "versatile", "id": "mudah dipadukan", "th": "ใส่ได้ทุกโอกาส"},
}
# 男裤专用词典：版型只到平角/三角/运动/宽松，前裆结构用囊袋/U凸/纯棉裆。
MEN_FIT = {
    "平角裤": {"en": "boxer briefs", "id": "boxer brief", "th": "บ็อกเซอร์"},
    "三角裤": {"en": "briefs", "id": "celana dalam", "th": "กางเกงใน"},
    "运动": {"en": "sport briefs", "id": "sport brief", "th": "กางเกงกีฬา"},
    "宽松": {"en": "loose boxer shorts", "id": "boxer longgar", "th": "บ็อกเซอร์หลวม"},
}
MEN_CRAFT = {
    "无痕裁剪": {"en": "seamless-cut edges", "id": "potongan seamless", "th": "ตัดไร้ตะเข็บ"},
    "包边": {"en": "bound edges", "id": "tepi dibalut", "th": "ขอบเย็บ"},
    "压线": {"en": "topstitching", "id": "jahitan hias", "th": "เดินเส้น"},
    "U凸立体": {"en": "3D contour pouch", "id": "kantong kontur 3D", "th": "กระเป๋าทรง 3D"},
    "其他": {
        "en": "finish as per care label",
        "id": "finish sesuai label perawatan",
        "th": "งานตัดเย็บตามป้ายดูแล",
        "zh": "其他工艺，以洗标为准",
    },
}
MEN_STYLE = {
    "通勤": {"en": "office-ready", "id": "siap kantor", "th": "ใส่ออฟฟิศ"},
    "休闲": {"en": "everyday casual", "id": "kasual", "th": "ลำลอง"},
    "运动": {"en": "sporty", "id": "sporty", "th": "กีฬา"},
    "居家": {"en": "loungewear", "id": "santai di rumah", "th": "ใส่ในบ้าน"},
}
MEN_GUSSET = {
    "囊袋": {"en": "contour pouch", "id": "kantong kontur", "th": "กระเป๋าทรง"},
    "U凸": {"en": "U-convex pouch", "id": "kantong U-convex", "th": "กระเป๋าทรง U"},
    "纯棉裆": {"en": "cotton gusset", "id": "gusset katun", "th": "เป้าฝ้าย"},
    "其他": {
        "en": "pouch as per care label",
        "id": "kantong sesuai label perawatan",
        "th": "กระเป๋าตามป้ายดูแล",
        "zh": "其他前裆，以洗标为准",
    },
}
MEN_SELLING = {
    "透气": {"en": "breathable", "id": "bernapas", "th": "ระบายอากาศ"},
    "不勒": {"en": "no digging", "id": "tidak menekan", "th": "ไม่รัด"},
    "无痕": {"en": "invisible under clothes", "id": "tidak terlihat", "th": "เนียนไร้รอย"},
    "支撑": {"en": "supportive hold", "id": "dukungan nyaman", "th": "พยุงกระชับ"},
    "舒适": {"en": "all-day comfort", "id": "nyaman sepanjang hari", "th": "สบายทั้งวัน"},
    "百搭": {"en": "versatile", "id": "mudah dipadukan", "th": "ใส่ได้ทุกโอกาส"},
}

CUP = {"3/4 杯": {"en": "3/4 cup", "id": "cup 3/4", "th": "คัพ 3/4"}}
STRAP = {
    "可拆卸": {"en": "removable straps", "id": "tali yang bisa dilepas", "th": "สายถอดได้"},
    "固定": {"en": "fixed straps", "id": "tali tetap", "th": "สายติดแน่น"},
    "不可拆卸": {"en": "fixed straps", "id": "tali tetap", "th": "สายติดแน่น"},
    "交叉": {"en": "cross-back straps", "id": "tali silang", "th": "สายไขว้หลัง"},
    "无肩带": {"en": "strapless", "id": "tanpa tali", "th": "ไร้สาย"},
}
FABRIC = {
    "锦纶 82% / 氨纶 18%": {
        "en": "Nylon 82% / Spandex 18%",
        "id": "Nilon 82% / Spandex 18%",
        "th": "ไนลอน 82% / สแปนเด็กซ์ 18%",
    },
    "锦纶/氨纶": {"en": "Nylon / Spandex", "id": "Nilon / Spandex", "th": "ไนลอน / สแปนเด็กซ์"},
    "棉/氨纶": {"en": "Cotton / Spandex", "id": "Katun / Spandex", "th": "คอตตอน / สแปนเด็กซ์"},
    "莫代尔": {"en": "Modal", "id": "Modal", "th": "โมดัล"},
    "西装面料": {"en": "suit fabric", "id": "kain setelan", "th": "ผ้าสูท"},
    "牛仔": {"en": "denim", "id": "denim", "th": "เดนิม"},
    "蕾丝/网纱": {"en": "Lace / Mesh", "id": "Lace / Mesh", "th": "ลูกไม้ / ตาข่าย"},
    "其他": {"en": "soft stretch fabric", "id": "bahan stretch lembut", "th": "ผ้ายืดนุ่ม"},
}
# 男裤的“其他面料”不能写成 soft stretch fabric（会被平台当成真实成分），
# 统一落到“以洗标/实测为准”，并且不携带任何百分比。
MEN_FABRIC = {
    **FABRIC,
    "其他": {
        "en": "fabric composition as per care label",
        "id": "komposisi bahan sesuai label perawatan",
        "th": "ส่วนผสมผ้าตามป้ายดูแล",
        "zh": "面料成分以洗标为准",
    },
}
LACE = {
    "无痕冰丝": {"en": "soft ice-silk", "id": "bahan ice silk lembut", "th": "ไอซ์ซิลค์เนียน"},
    "蕾丝": {"en": "soft lace trim", "id": "detail lace lembut", "th": "ลูกไม้เนื้อนุ่ม"},
}
SELLING = {
    "聚拢": {"en": "supportive lift", "id": "angkat & bentuk", "th": "ยกกระชับ"},
    "不勒": {"en": "no digging", "id": "tidak menekan", "th": "ไม่รัด"},
    "透气": {"en": "breathable", "id": "bernafas", "th": "ระบายอากาศ"},
    "无痕": {"en": "invisible under clothes", "id": "tidak terlihat", "th": "เนียนไร้รอย"},
    "防滑": {"en": "stay-put fit", "id": "tidak melorot", "th": "ไม่เลื่อน"},
    "舒适": {"en": "all-day comfort", "id": "nyaman sepanjang hari", "th": "สบายทั้งวัน"},
}

# 模板模式使用的演示知识块，与 knowledge/seed_data.py 的编号一致。
# 即使不查库也要给出 sources，否则第 3 步的"参考来源"卡片会是空的，
# 学生会误以为检索坏了。
SOURCES = [
    {
        "code": "KN-CRAFT-021",
        "title": "工艺库 · 果冻条支撑结构",
        "note": "替代钢圈，压力分散，适合日常久穿。",
    },
    {
        "code": "KN-FAB-012",
        "title": "面料库 · 冰丝面料",
        "note": "锦纶 82% / 氨纶 18%，克重 180g/m²，透气 312 mm/s。",
    },
    {
        "code": "KN-CRAFT-008",
        "title": "工艺库 · 无感标签",
        "note": "标签转印，避免颈后刺痒。",
    },
    {
        "code": "KN-SIZE-003",
        "title": "尺码库 · 亚洲→东南亚换算",
        "note": "下胸围 68–88cm，罩杯按亚洲码标注并附测量方式。",
    },
]

# 女裤模板的知识来源：不能复用上面的文胸 KN-SIZE-003（下胸围/罩杯），
# 否则 Sources 卡片会在女裤商品里出现 bra 术语。检索层也会过滤 bra 尺码块。
SOURCES_WOMEN = [
    {
        "code": "KN-CRAFT-021",
        "title": "工艺库 · 无痕裁剪结构",
        "note": "无痕裁剪减少缝线摩擦，适合日常贴身穿着。",
    },
    {
        "code": "KN-FAB-018",
        "title": "面料库 · 蕾丝与网纱",
        "note": "蕾丝/网纱用于透气与轻量，贴肤款优先软蕾丝。",
    },
    {
        "code": "KN-CRAFT-008",
        "title": "工艺库 · 无感标签",
        "note": "标签转印，避免腰后刺痒。",
    },
    {
        "code": "KN-SIZE-011",
        "title": "尺码库 · 裤装腰围/臀围换算",
        "note": "裤装按腰围、臀围厘米数选码，并注明测量方式；男女裤共用同一套量体口径。",
    },
]


SOURCES_MEN = [
    {
        "code": "KN-CRAFT-031",
        "title": "工艺库 · 男士 U 凸囊袋",
        "note": "立体囊袋减少压迫，前裆走线按人体结构分片。",
    },
    {
        "code": "KN-FAB-021",
        "title": "面料库 · 男士棉氨面料",
        "note": "棉/氨纶混纺兼顾吸湿与回弹，日常穿着不闷。",
    },
    {
        "code": "KN-CRAFT-008",
        "title": "工艺库 · 无感标签",
        "note": "标签转印，避免腰后刺痒。",
    },
    {
        "code": "KN-SIZE-021",
        "title": "尺码库 · 男裤腰围/臀围换算",
        "note": "按腰围、臀围厘米数选码，并注明测量方式。",
    },
]


# 统一读取 attributes.items[key].value：列表用 " / " 连接，
# 让"卖点"这类多值字段也能直接进标题和描述。
def _value(product: Product, key: str, default: str = "") -> str:
    """
    读取商品某项属性的值，缺失时给默认值。

    参数：product —— 商品；key —— 属性键；default —— 缺省文案。
    返回：str；value 是列表时用 " / " 连接。
    回退：attributes 为空/格式异常时返回 default。
    流程：第3步 生成内容（模板取数）。
    """
    attributes = product.attributes or {}
    items = attributes.get("items", {}) if isinstance(attributes, dict) else {}
    item = items.get(key)
    if isinstance(item, dict):
        value = item.get("value", default)
        if isinstance(value, list):
            return " / ".join(str(part) for part in value)
        return str(value)
    return default


def _is_women(product: Product) -> bool:
    """女裤走独立模板；未知品类按文胸处理，兼容老数据。"""
    return getattr(product, "garment_type", "bra") == "women_panty"


def _is_men(product: Product) -> bool:
    """男裤走独立模板；未知品类回退文胸。"""
    return getattr(product, "garment_type", "bra") == "men_panty"


def _contains_men_forbidden(text: str) -> bool:
    """男裤文案禁用女性/颈部/文胸词；按单词边界匹配，避免 brand 命中 bra。"""
    lowered = text.lower()
    phrases = (
        "back neck",
        "neck label",
        "neckline",
        "women's",
        "women’s",
        "underwire",
    )
    if any(phrase in lowered for phrase in phrases):
        return True
    words = set(re.findall(r"[a-z']+", lowered))
    return bool(words & {"neck", "bra", "cup", "woman", "women", "panty", "bust", "breast", "female"})


def _contains_women_terms(text: str) -> bool:
    """男裤文案禁用女裤/女性词，避免平台把男裤归到女裤类目。"""
    lowered = text.lower()
    return any(
        term in lowered
        for term in ("女裤", "女士", "女款", "women", "woman", "ladies", "panty")
    )


def _contains_pants_terms(text: str) -> bool:
    """女裤文案禁用外裤词：Pants/Trousers/女裤/长裤/直筒裤。

    模型偶尔会把“内裤”写成“高腰直筒裤/女裤”；这类词一旦进标题，
    商品会被平台归到外裤类目，所以命中就整份回落女裤模板。
    """
    lowered = text.lower()
    return any(
        term in lowered
        for term in ("pants", "trousers", "女裤", "长裤", "直筒裤")
    )


def _contains_other_placeholder(text: str) -> bool:
    """craft/gusset 的 Other 占位不能直接进 listing，回落模板改用洗标文案。"""
    return "Other" in text or "其他" in text


# 中文卖点 → 目标语言短句；未知值走"其他"对应译名，
# 保证 bullets 条数稳定（模板版固定 5 条中的前几条）。
def _selling_points(product: Product, language: str) -> list[str]:
    """
    把卖点属性拆成列表并翻译成目标语言。

    参数：product —— 商品；language —— 目标语言。
    返回：list[str]，最多 4 条。
    回退：未知卖点保留原文；属性为空时用默认卖点。
    流程：第3步 生成内容（模板与提示词共用）。
    """
    if _is_men(product):
        raw = _value(product, "selling_points", "透气 / 不勒 / 支撑 / 舒适")
        table = MEN_SELLING
    elif _is_women(product):
        raw = _value(product, "selling_points", "不勒 / 透气 / 垂感 / 舒适")
        table = SELLING_W
    else:
        raw = _value(product, "selling_points", "聚拢 / 不勒 / 透气 / 无痕")
        table = SELLING
    parts = [part.strip() for part in raw.replace("、", "/").split("/") if part.strip()]
    return [table.get(part, {}).get(language, part) for part in parts]


# 按 语言×平台 生成三版标题：TikTok 短、Shopee 中、Lazada 长，
# 模板标题就带平台后缀（"Shopee 热卖"等），这样模板和模型版风格接近，
# 用户切换模型时不会觉得是两个产品。
def _titles(
    language: str,
    platform: str,
    garment_type: str = "bra",
    product: Product | None = None,
) -> dict[str, str]:
    """
    按语言与平台给出三版本标题（稳转化/社交/促销）。

    参数：language —— 目标语言；platform —— 平台 key（决定字数上限）。
    返回：dict：stable/social/promo 三条标题。
    回退：不抛异常，未知语言回落英文。
    流程：第3步 生成内容（模板标题来源）。
    """
    if garment_type == "men_panty":
        if product is None:
            raise ValueError("men_panty titles require product")
        return _men_titles(language, platform, product)
    if garment_type == "women_panty":
        if product is None:
            raise ValueError("women_panty titles require product")
        return _women_titles(language, platform, product)
    if language == "zh":
        titles = {
            "stable": "无痕支撑文胸 — 无钢圈、不勒、紧身衣也不显痕",
            "social": "穿上就忘记的舒适 — 无钢圈、无勒痕",
            "promo": "最后一批：无痕支撑文胸 — 限时优惠，S–XL 少量库存",
        }
    elif language == "id":
        titles = {
            "stable": "Bra Seamless Support — Tanpa Kawat, Tidak Menekan, Tidak Terlihat",
            "social": "Bra yang Terlupakan Saat Dipakai — Tanpa Kawat, Tanpa Garis",
            "promo": "Promo Terakhir: Bra Seamless Support — Best Seller, Diskon 30%",
        }
    elif language == "th":
        titles = {
            "stable": "บราไร้โครงซัพพอร์ต — ไม่รัด เนียนไร้รอย ใส่กับเสื้อรัดรูปก็ไม่เห็น",
            "social": "บราที่ใส่แล้วลืมว่าตัวเองใส่ — ไร้โครง ไร้รอย",
            "promo": "โอกาสสุดท้าย: บราไร้โครงซัพพอร์ต — ลด 30% มีจำนวนจำกัด",
        }
    else:
        titles = {
            "stable": "Seamless Support Bra — No Underwire, No Digging, Invisible Under Tight Tops",
            "social": "The Bra You Forget You're Wearing — No Underwire, No Lines",
            "promo": "Last Chance: Seamless Support Bra — Best Seller, 30% Off",
        }
    if platform in {"shopee", "lazada"}:
        suffix = {
            "en": " | Seamless, Wire-Free, Everyday Comfort",
            "id": " | Seamless, Tanpa Kawat, Nyaman Sehari-hari",
            "th": " | เนียน ไร้โครง สบายทุกวัน",
            "zh": "｜无痕、无钢圈、日常舒适",
        }[language]
        return {key: value + suffix for key, value in titles.items()}
    return titles


# 卖点按肩带类型分支（可拆卸/交叉/无肩带…）决定第 2 条讲什么；
# social/promo 覆盖前两条，让三个版本的差异肉眼可见，
# 而不是同一套卖点换个标题。
def _bullets(language: str, variant: str, product: Product) -> list[str]:
    """
    按语言、版本生成卖点列表（结合面料/杯型/工艺等事实）。

    参数：language —— 目标语言；variant —— stable/social/promo；
          product —— 属性来源。
    返回：list[str]，3~4 条。
    回退：事实缺失时用通用文案，不抛异常。
    流程：第3步 生成内容。
    """
    if _is_men(product):
        return _men_bullets(language, variant, product)
    if _is_women(product):
        return _women_bullets(language, variant, product)
    strap = _value(product, "strap", "可拆卸")
    craft = _value(product, "craft", "")
    has_jelly = "果冻条" in craft
    raw_fabric = _value(product, "fabric", "锦纶 82% / 氨纶 18%")
    fabric = FABRIC.get(raw_fabric, {}).get(language, raw_fabric)

    if language == "zh":
        if strap == "可拆卸":
            strap_line = "可拆卸肩带：常规穿法或交叉穿法都可以。"
        elif strap == "固定":
            strap_line = "固定肩带，一天下来不滑落。"
        elif strap == "交叉":
            strap_line = "交叉肩带，穿工字背心也不露。"
        elif strap == "无肩带":
            strap_line = "无肩带设计，适合露肩领口。"
        else:
            strap_line = f"肩带：{strap}。"

        base = [
            "果冻条支撑，替代钢圈，托得住但不勒。"
            if has_jelly
            else "无钢圈结构，柔软承托，不硬压。",
            "冰丝面料，贴身穿不闷，紧身衣也不显痕。",
            "无感标签，后颈不刺痒；肩带不往下滑。",
            "透气杯面，通勤久坐也清爽。",
            strap_line,
        ]
        if variant == "social":
            base[0] = "回家不想第一时间脱掉的文胸，舒服到会忘记自己穿着。"
            base[1] = "穿紧身 T 恤也没有痕，这件我已经回购了。"
        elif variant == "promo":
            base[0] = "本周限时优惠，S–XL 少量库存。"
            base[1] = f"{fabric} 面料，凉爽不闷，一整天不勒。"
        return base

    if language == "th":
        if strap == "可拆卸":
            strap_line = "สายถอดได้: ใส่แบบปกติหรือไขว้หลังก็ได้"
        elif strap == "固定":
            strap_line = "สายติดแน่น ไม่เลื่อนตลอดวัน"
        elif strap == "交叉":
            strap_line = "สายไขว้หลัง ซ่อนใต้เสื้อracerback"
        elif strap == "无肩带":
            strap_line = "ไร้สาย เหมาะกับเสื้อคอเปิด"
        else:
            strap_line = f"สาย: {STRAP.get(strap, {}).get('th', strap)}"

        base = [
            "โครงเจลลี่ซัพพอร์ตแทนโครงเหล็ก ยกกระชับแต่ไม่กดเจ็บ"
            if has_jelly
            else "ไร้โครงเหล็ก เนื้อนุ่มพยุงทรงได้โดยไม่กดทับ",
            "ผ้าไอซ์ซิลค์นุ่มแนบเนื้อ ใส่กับเสื้อรัดรูปก็เนียน",
            "ไม่มีป้ายที่ระคายผิว สายไม่กดไหล่",
            "คัพระบายอากาศ ใส่ทั้งวันก็สบาย",
            strap_line,
        ]
        if variant == "social":
            base[0] = "บราที่ใส่แล้วไม่อยากถอดทันทีที่ถึงบ้าน — สบายจนลืมว่าใส่"
            base[1] = "ใส่เสื้อรัดรูปก็ไม่มีรอย นี่คือตัวที่ซื้อซ้ำ"
        elif variant == "promo":
            base[0] = "โปรสัปดาห์นี้ จำนวนจำกัด S–XL"
            base[1] = f"ผ้า {fabric} เย็นสบาย ไม่รัดทั้งวัน"
        return base

    if language == "id":
        if strap == "可拆卸":
            strap_line = "Tali bisa dilepas: pakai klasik atau cross-back."
        elif strap == "固定":
            strap_line = "Tali tetap, tidak melorot seharian."
        elif strap == "交叉":
            strap_line = "Tali silang, tidak terlihat di atasan racerback."
        elif strap == "无肩带":
            strap_line = "Tanpa tali, cocok untuk atasan terbuka."
        else:
            strap_line = f"Tali {STRAP.get(strap, {}).get('id', strap)}."

        base = [
            "Dukungan jelly strip mengangkat tanpa kawat yang menyakitkan."
            if has_jelly
            else "Dukungan tanpa kawat, tanpa tekanan yang menyakitkan.",
            "Kain ice silk lembut menghilang di balik pakaian ketat.",
            "Tanpa label — tidak gatal, tali tidak menekan.",
            "Cup breathable, tetap sejuk sepanjang hari.",
            strap_line,
        ]
        if variant == "social":
            base[0] = "Aku lupa sedang memakai bra — senyaman itu, tanpa kawat."
            base[1] = "Pakai kaus ketat pun tidak ada garis; ini yang bikin aku repurchase."
        elif variant == "promo":
            base[0] = "Harga promo terakhir minggu ini — stok size S–XL terbatas."
            base[1] = f"Bahan {fabric}, tetap adem dan tidak menekan seharian."
        return base

    if strap == "可拆卸":
        strap_line = "Removable straps: wear it classic or cross-back."
    elif strap == "固定":
        strap_line = "Fixed straps stay put all day."
    elif strap == "交叉":
        strap_line = "Cross-back straps stay hidden under racerback tops."
    elif strap == "无肩带":
        strap_line = "Strapless design for open necklines."
    else:
        strap_line = f"{STRAP.get(strap, {}).get('en', strap).capitalize()}."

    base = [
        "Jelly-strip support lifts without a painful underwire."
        if has_jelly
        else "Wire-free support without a rigid, painful underwire.",
        "Cloud-soft ice-silk fabric disappears under fitted clothes.",
        "Tagless back — no itchy labels, no digging straps.",
        "Breathable cups keep you cool from 9 to 9.",
        strap_line,
    ]
    if variant == "social":
        base[0] = "I forgot I was wearing a bra — that is how comfortable it is, no underwire."
        base[1] = "No lines under a tight tee. This is the one I keep repurchasing."
    elif variant == "promo":
        base[0] = "Last chance this week — limited S–XL stock at 30% off."
        base[1] = f"{fabric} feels cool and pressure-free all day."
    return base


# 模板描述固定结构：品类/杯型/花边/面料/卖点/SKU。
# 先给结构再让模型改写，模型失败时这段仍是一篇可用的描述。
def _description(language: str, variant: str, product: Product) -> str:
    """
    按语言与版本生成商品描述段落。

    参数：language —— 目标语言；variant —— 版本；product —— 属性来源。
    返回：str，含杯型/面料/工艺/场景的多句描述。
    回退：缺属性时省略对应句子，不抛异常。
    流程：第3步 生成内容。
    """
    if _is_men(product):
        return _men_description(language, variant, product)
    if _is_women(product):
        return _women_description(language, variant, product)
    category = CATEGORY.get(_value(product, "category", "文胸"), {}).get(language, "bra")
    cup = CUP.get(_value(product, "cup", "3/4 杯"), {}).get(language, "3/4 cup")
    lace = LACE.get(_value(product, "lace", "无痕冰丝"), {}).get(language, "ice-silk finish")
    raw_fabric = _value(product, "fabric", "锦纶 82% / 氨纶 18%")
    fabric = FABRIC.get(raw_fabric, {}).get(language, raw_fabric)
    craft = _value(product, "craft", "")
    has_jelly = "果冻条" in craft
    points = ("、" if language == "zh" else ", ").join(
        _selling_points(product, language)
    )
    sku = product.sku

    if language == "zh":
        raw_category = _value(product, "category", "文胸")
        raw_cup = _value(product, "cup", "3/4 杯")
        raw_lace = _value(product, "lace", "无痕冰丝")
        body = (
            f"{raw_category}，{raw_cup}，{raw_lace}工艺。为长时间穿着和紧身衣设计："
            f"{'果冻条支撑替代钢圈' if has_jelly else '无钢圈结构保持版型'}，柔软承托但不压迫。"
            f"面料 {raw_fabric}；{points}。SKU {sku}。"
        )
        if variant == "social":
            return "我一直在找一件回家不用急着脱的文胸。" + body
        if variant == "promo":
            return body + " 本周限时优惠，下单前先看尺码表。"
        return body

    if language == "th":
        body = (
            f"{category} {cup} แต่งด้วย{lace} ออกแบบสำหรับวันยาวๆ และเสื้อรัดรูป: "
            f"{'โครงเจลลี่แทนโครงเหล็ก' if has_jelly else 'ไร้โครงแต่คงทรง'} พยุงทรงนุ่มโดยไม่กดทับ "
            f"ผ้า {fabric}; {points} SKU {sku}."
        )
        if variant == "social":
            return "ฉันหาบราที่ไม่ต้องรีบถอดตอนถึงบ้านอยู่เสมอ " + body
        if variant == "promo":
            return body + " โปรจำนวนจำกัด เช็กตารางไซซ์ก่อนสั่งซื้อ"
        return body

    if language == "id":
        body = (
            f"{category} dengan {cup}, {lace}. Dibuat untuk hari panjang dan atasan ketat: "
            f"{'dukungan jelly strip menggantikan kawat' if has_jelly else 'konstruksi tanpa kawat menjaga bentuk'}, jadi tetap nyaman tanpa tekanan. "
            f"Bahan {fabric}; {points}. SKU {sku}."
        )
        if variant == "social":
            return "Aku cari bra yang tidak perlu dilepas saat sampai rumah. " + body
        if variant == "promo":
            return body + " Stok promo terbatas; cek size chart sebelum checkout."
        return body

    body = (
        f"{category} in a {cup} fit, finished in {lace}. Built for long days and tight tops: "
        f"{'a flexible jelly strip replaces the metal underwire' if has_jelly else 'a wire-free construction keeps its shape'}, so you get a smooth, "
        f"supportive shape without the pressure. {fabric}; {points}. SKU {sku}."
    )
    if variant == "social":
        return "I wanted a bra I would not rush to take off at home. " + body
    if variant == "promo":
        return body + " Limited promo stock this week — check the size chart before checkout."
    return body


# 每个语言 6 个关键词：品类 + 花边 + 面料 + 风格 + 平台常用词，
# 去重后不足时用兜底词补齐，保证平台要求的"关键词覆盖"不为空。
def _keywords(
    language: str, garment_type: str = "bra", product: Product | None = None
) -> list[str]:
    """
    按语言给出搜索关键词列表。

    参数：language —— 目标语言；garment_type —— 品类；product —— 女裤需要读 waist_type
          生成对应腰型关键词（中/低腰不能写高腰）。
    返回：list[str]。
    回退：未知语言回落英文；未知腰型回退“高腰”；不抛异常。
    流程：第3步 生成内容。
    """
    if garment_type == "men_panty":
        return _men_keywords(language)
    if garment_type == "women_panty":
        return _women_keywords(language, product)
    if language == "zh":
        return [
            "无痕文胸",
            "无钢圈文胸",
            "舒适文胸",
            "日常文胸",
            "聚拢文胸",
            "透气文胸",
        ]
    if language == "th":
        return [
            "บราไร้โครง",
            "บราเนียน",
            "บราใส่สบาย",
            "บราซัพพอร์ต",
            "บราไร้รอย",
            "บราทำงาน",
        ]
    if language == "id":
        return [
            "bra seamless",
            "bra tanpa kawat",
            "bra nyaman",
            "bra sehari-hari",
            "bra support",
            "bra tidak terlihat",
        ]
    return [
        "seamless bra",
        "no underwire bra",
        "supportive bra",
        "invisible bra",
        "everyday bra",
        "comfort bra",
    ]


# 缺省尺码表（S–XL 下胸围/上胸围厘米数）：识别不到洗标、用户也没填时，
# 详情页和导出 CSV 仍要有表可展示；真实数据由 attributes.size_chart 覆盖。
DEFAULT_SIZE_CHART = [
    {"size": "S", "underbust": "68–72", "bust": "78–82"},
    {"size": "M", "underbust": "73–77", "bust": "83–87"},
    {"size": "L", "underbust": "78–82", "bust": "88–92"},
    {"size": "XL", "underbust": "83–88", "bust": "93–98"},
]

# 女裤默认尺码（腰围/臀围 cm），只在用户没填尺码表时兜底。
DEFAULT_WOMEN_SIZE_CHART = [
    {"size": "S", "waist": "62–66", "hip": "86–90"},
    {"size": "M", "waist": "67–71", "hip": "91–95"},
    {"size": "L", "waist": "72–77", "hip": "96–101"},
    {"size": "XL", "waist": "78–84", "hip": "102–108"},
]


# 男裤默认尺码（腰围/臀围 cm），比女裤整体大一号；只在用户没填时兜底。
DEFAULT_MEN_SIZE_CHART = [
    {"size": "S", "waist": "70–74", "hip": "88–92"},
    {"size": "M", "waist": "75–79", "hip": "93–97"},
    {"size": "L", "waist": "80–86", "hip": "98–104"},
    {"size": "XL", "waist": "87–94", "hip": "105–112"},
]


# 优先用属性里的尺码表，但要求三项字段齐全，否则回落默认表：
# 半张表（只有 S/M 没胸围）上传平台会被判"信息不完整"，
# 不如给一张完整但标注为参考的默认表。
def _size_chart(product: Product | None = None) -> list[dict[str, str]]:
    """
    取商品尺码表；没有则用内置默认尺码表（S/M/L/XL）。

    参数：product —— 商品，读 attributes.size_chart。
    返回：list[dict[str, str]]，每行含尺码与胸围等列。
    回退：行数据不合法时过滤；整体为空时返回 DEFAULT_SIZE_CHART，保证详情图有表可画。
    流程：第3步 生成内容 → 第6步 详情长图/导出 CSV。
    """
    pants = bool(product is not None and (_is_women(product) or _is_men(product)))
    wanted = (
        DEFAULT_MEN_SIZE_CHART
        if product is not None and _is_men(product)
        else DEFAULT_WOMEN_SIZE_CHART
        if pants
        else DEFAULT_SIZE_CHART
    )
    needed = ("size", "waist", "hip") if pants else ("size", "underbust", "bust")
    if product is not None and isinstance(product.attributes, dict):
        rows = product.attributes.get("size_chart")
        if isinstance(rows, list):
            clean: list[dict[str, str]] = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                values = {key: str(row.get(key, "")).strip() for key in needed}
                if all(values.values()):
                    clean.append(values)
            if clean:
                return clean
    return wanted


# 模板版 listing：非法语言/平台/版本一律回落到 en/tiktok/stable，
# 而不是抛 422——用户从旧链接进来时仍能看到结果；
# variant_previews 同时给出三个版本的标题，前端可以立即对比切换。
def _template_listing(
    product: Product,
    platform: str,
    language: str,
    variant: str,
    sources: list[dict[str, Any]] | None = None,
    rag: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    不用模型也能产出一份完整文案（模板兜底）。

    参数：product —— 商品；platform/language/variant —— 目标；sources —— 知识片段；
          rag —— 检索元信息。
    返回：dict：title/bullets/description/keywords/size_chart/fabric/care/sources/
          model="template"/mock=True 等。
    回退：纯本地拼装，不联网、不抛异常——保证"生成内容"这一步永远有结果。
    流程：第3步 生成内容（无 Key / 模型失败时的兜底）。
    """
    language = language if language in LANGUAGE_LABELS else "en"
    platform = platform if platform in PLATFORM_LABELS else "tiktok"
    variant = variant if variant in VARIANT_LABELS else "stable"
    garment_type = getattr(product, "garment_type", "bra")
    titles = _titles(language, platform, garment_type, product)
    scores = VARIANT_META[variant]["scores"]
    raw_fabric = _value(product, "fabric", "锦纶 82% / 氨纶 18%")

    previews = [
        {
            "id": key,
            "name": meta["name"],
            "tag": meta["tag"],
            "title": titles[key],
            "scores": meta["scores"],
            "note": meta["note"],
        }
        for key, meta in VARIANT_META.items()
    ]

    return {
        "title": titles[variant],
        "bullets": _bullets(language, variant, product),
        "description": _description(language, variant, product),
        "keywords": _keywords(language, garment_type, product),
        "size_chart": _size_chart(product),
        "fabric": (MEN_FABRIC if garment_type == "men_panty" else FABRIC)
        .get(raw_fabric, {})
        .get(language, raw_fabric),
        "care": {
            "en": "Hand wash cold · Do not bleach · Line dry",
            "id": "Cuci tangan air dingin · Jangan pakai pemutih · Keringkan dengan diangin-anginkan",
            "th": "ซักมือน้ำเย็น · ห้ามใช้สารฟอกขาว · ตากในที่ร่ม",
            "zh": "冷水手洗 · 不可漂白 · 阴凉处晾干",
        }[language],
        "scores": scores,
        "variant_previews": previews,
        "sources": sources
        or (
            SOURCES_WOMEN
            if garment_type == "women_panty"
            else SOURCES_MEN
            if garment_type == "men_panty"
            else SOURCES
        ),
        "rag": rag or {"query": "", "retrieved": 0, "fallback": True},
        "model": "template-v0",
        "mock": True,
        "cost_cny": 0.0,
        "platform": platform,
        "language": language,
        "variant": variant,
    }


# 两段式生成：① 先做一份完整模板（永远成功）；② 满足条件时再调 DeepSeek
# 覆盖 title/bullets/description/keywords，并同步 variant_previews 里的当前版本。
# 任何异常都只降级不抛出：model 加 "(fallback)"、mock=True、
# fallback_reason 截 300 字，第 3 步始终有可确认的文案。
def build_listing(
    product: Product,
    platform: str,
    language: str,
    variant: str,
    sources: list[dict[str, Any]] | None = None,
    rag: dict[str, Any] | None = None,
    zh_content: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    生成内容总入口：有 DeepSeek 就先走模型，失败或未配置时回落模板。

    参数：product —— 商品；platform/language/variant —— 目标；
          sources —— RAG 检索片段；rag —— 检索元信息；
          zh_content —— 同一平台/版本的中文原稿；非中文语言有值时作为翻译底稿。
    返回：dict，完整文案 + model/cost/latency/mock 标记与 fallback_reason。
    回退：未配置 key、模型报错、JSON 不合格都会回落 _template_listing，并把原因
          写进 fallback_reason 供前端提示；绝不把异常抛给路由层。
    流程：第3步 生成内容。
    """
    base = _template_listing(product, platform, language, variant, sources=sources, rag=rag)
    settings = get_settings()
    mode = settings.content_mode.strip().lower()

    if mode == "template":
        base["fallback_reason"] = "content_mode=template"
        return base
    if not settings.deepseek_api_key.strip():
        base["fallback_reason"] = "未配置 DEEPSEEK_API_KEY"
        return base

    try:
        generated = generate_copy(
            product,
            platform,
            language,
            variant,
            sources=base.get("sources") or [],
            zh_content=zh_content,
        )
        if _is_women(product) or _is_men(product):
            joined = " ".join(
                [
                    generated["title"],
                    generated["description"],
                    *generated["bullets"],
                    *(generated.get("keywords") or []),
                ]
            )
            bad = (
                contains_bra_terms(joined)
                or _contains_pants_terms(joined)
                or _contains_other_placeholder(joined)
            )
            if _is_men(product):
                bad = bad or _contains_women_terms(joined) or _contains_men_forbidden(joined)
                # Fabric=other 时不允许模型凭空补百分比/成分。
                if _value(product, "fabric", "").strip().lower() in {"其他", "other", ""}:
                    bad = bad or "%" in joined
            if bad:
                raise ValueError("模型输出含女性/颈部/文胸/外裤/Other 或凭空成分，已回落裤装模板")
        base["variant_previews"] = [
            {
                **preview,
                "title": generated["title"] if preview["id"] == base["variant"] else preview["title"],
            }
            for preview in base["variant_previews"]
        ]
        base.update(
            {
                "title": generated["title"],
                "bullets": generated["bullets"],
                "description": generated["description"],
                "keywords": generated["keywords"],
                "model": generated["model"],
                "mock": False,
                "usage": generated.get("usage", {}),
                "latency_ms": generated.get("latency_ms", 0),
                "cost_cny": generated.get("cost_cny", 0.0),
                "cost_note": generated.get("cost_note", ""),
                "fallback_reason": None,
            }
        )
    except Exception as exc:  # noqa: BLE001 - demo must keep working
        base["model"] = f"{settings.deepseek_model} (fallback)"
        base["mock"] = True
        base["latency_ms"] = 0
        base["cost_cny"] = 0.0
        base["fallback_reason"] = str(exc)[:300]
    return base


# ==================== 女裤模板（与文胸模板完全分开） ====================
# 女裤不共用 _titles/_bullets/_description 的原因：
# 那些函数里写死了 cup/strap/lace 的句式，靠 if 分支替换会把文案切碎，
# 也容易漏掉某个语言。独立函数让"女裤文案长什么样"一眼可见、可测试。

def _women_titles(language: str, platform: str, product: Product) -> dict[str, str]:
    """女裤/内裤三版标题；按版型选 panty/brief/thong，避免英文误写成外裤。"""
    fit = _value(product, "fit", "三角裤")
    noun_en = "Thong" if "丁字" in fit else "Brief" if "三角" in fit or "平角" in fit else "Panty"
    # 中文标题按品类落到内裤词，不再用“女裤/直筒裤/长裤”这类外裤词。
    noun_zh = "丁字裤" if "丁字" in fit else "平角内裤" if "平角" in fit else "三角裤" if "三角" in fit else "内裤"
    noun_id = "Celana Dalam"
    noun_th = "กางเกงใน"
    # 腰型必须跟随识别/确认的 waist_type：中腰、低腰款写成高腰是“看起来成功但事实错误”。
    raw_waist = _value(product, "waist_type", "高腰")
    waist_meta = WAIST_TYPE.get(raw_waist, WAIST_TYPE["高腰"])
    waist_zh = raw_waist if raw_waist in WAIST_TYPE else "高腰"
    waist_en = waist_meta["en"]
    waist_en_title = waist_en.replace(" ", "-").title()
    waist_id = waist_meta["id"].title()
    waist_th = waist_meta["th"]
    if language == "zh":
        titles = {
            "stable": f"{waist_zh}{noun_zh} — 不勒腰、无痕贴合、通勤一条够",
            "social": f"这条{noun_zh}坐下也不勒 — {waist_zh}显腿长，通勤约会都能穿",
            "promo": f"最后一批：{waist_zh}{noun_zh} — 限时优惠，S–XL 少量库存",
        }
    elif language == "id":
        titles = {
            "stable": f"{noun_id} {waist_id} — Tidak Menekan, Nyaman, Siap Dipakai Harian",
            "social": f"{noun_id} yang Tidak Terasa Ditekan Saat Duduk — {waist_id}, Nyaman Seharian",
            "promo": f"Promo Terakhir: {noun_id} {waist_id} — Stok S–XL Terbatas",
        }
    elif language == "th":
        titles = {
            "stable": f"{noun_th}{waist_th} — ไม่รัด เนียนกระชับ ใส่ได้ทุกวัน",
            "social": f"{noun_th}ที่ใส่แล้วไม่รัดเวลานั่ง — {waist_th} ใส่สบายทั้งวัน",
            "promo": f"โอกาสสุดท้าย: {noun_th}{waist_th} — ลดพิเศษ จำนวนจำกัด",
        }
    else:
        titles = {
            "stable": f"{waist_en_title} Women's {noun_en} — No Digging, Clean Lines, Everyday Comfort",
            "social": f"The {noun_en} That Never Digs In When You Sit — {waist_en.title()}, Flattering Fit",
            "promo": f"Last Chance: {waist_en_title} {noun_en} — Limited S–XL Stock",
        }
    if platform in {"shopee", "lazada"}:
        suffix = {
            "en": " | Comfort Waist, Breathable, Everyday",
            "id": " | Pinggang Nyaman, Bernapas, Setiap Hari",
            "th": " | เอวสบาย ระบายอากาศ ใส่ได้ทุกวัน",
            "zh": "｜舒适腰头、透气、日常百搭",
        }[language]
        return {key: value + suffix for key, value in titles.items()}
    return titles


def _women_bullets(language: str, variant: str, product: Product) -> list[str]:
    """女裤卖点：只使用腰型/版型/面料/工艺/内裆/风格/卖点。"""
    waist = _value(product, "waist_type", "高腰")
    fit = _value(product, "fit", "直筒")
    raw_fabric = _value(product, "fabric", "西装面料")
    fabric = FABRIC.get(raw_fabric, {}).get(language, raw_fabric)
    craft = _value(product, "craft", "压线")
    gusset = _value(product, "gusset", "纯棉裆")
    craft = "其他" if craft in {"Other", "other", "OTHER"} else craft
    gusset = "其他" if gusset in {"Other", "other", "OTHER"} else gusset
    style = _value(product, "style", "通勤")
    waist_t = WAIST_TYPE.get(waist, {}).get(language, waist)
    fit_t = FIT.get(fit, {}).get(language, fit)
    craft_t = CRAFT_W.get(craft, {}).get(language, craft)
    gusset_t = GUSSET.get(gusset, {}).get(language, gusset)
    style_t = STYLE_W.get(style, {}).get(language, style)

    if language == "zh":
        base = [
            f"{waist_t}{fit_t}版型，腰头不卷边、坐下不勒。",
            f"{fabric}面料，垂感自然，久坐也不容易皱。",
            f"{craft_t}工艺 + {gusset_t}，贴身穿也舒服。",
            f"{style_t}场景，一条搭衬衫、针织、T 恤都行。",
        ]
        if variant == "social":
            base[0] = f"终于找到一条坐下不勒肚子的女裤，{waist_t}还把腿拉长了。"
            base[1] = f"{fabric}垂感很好，通勤穿一天也不塌。"
        elif variant == "promo":
            base[0] = "本周限时优惠，S–XL 少量库存，先看尺码表再下单。"
        return base
    if language == "id":
        base = [
            f"Potongan {waist_t} {fit_t}, pinggang tidak melipat dan tidak menekan saat duduk.",
            f"Bahan {fabric} jatuh indah dan tidak mudah kusut seharian.",
            f"{craft_t} dengan {gusset_t}, nyaman dipakai langsung di kulit.",
            f"Cocok untuk gaya {style_t}; mudah dipadukan dengan kemeja, knit, atau kaos.",
        ]
        if variant == "social":
            base[0] = f"Akhirnya celana yang tidak menekan perut saat duduk — {waist_t} bikin kaki lebih panjang."
            base[1] = f"Bahan {fabric} jatuh indah, tetap rapi seharian di kantor."
        elif variant == "promo":
            base[0] = "Promo minggu ini, stok S–XL terbatas. Cek size chart sebelum checkout."
        return base
    if language == "th":
        base = [
            f"ทรง{waist_t} {fit_t} เอวไม่พับ ไม่รัดเวลานั่ง",
            f"ผ้า{fabric} ทรงทิ้งตัวสวย ไม่ยับง่ายแม้ใส่ทั้งวัน",
            f"งาน{craft_t} พร้อม{gusset_t} ใส่แนบผิวก็สบาย",
            f"ใส่ได้ทั้ง{style_t} จับคู่เสื้อเชิ้ต นิตแวร์ หรือเสื้อยืดก็ได้",
        ]
        if variant == "social":
            base[0] = f"ในที่สุดก็เจอกางเกงที่ไม่รัดพุงเวลานั่ง — {waist_t}ช่วยให้ขาดูยาว"
            base[1] = f"ผ้า{fabric}ทิ้งตัวสวย ใส่ทำงานทั้งวันก็ยังเรียบ"
        elif variant == "promo":
            base[0] = "โปรสัปดาห์นี้ จำนวนจำกัด S–XL เช็กตารางไซซ์ก่อนสั่ง"
        return base
    base = [
        f"{waist_t.capitalize()} {fit_t} cut — the waistband will not roll or dig in when you sit.",
        f"{fabric.capitalize()} with a clean finish that stays smooth through a long day.",
        f"{craft_t.capitalize()} and a {gusset_t} for comfortable all-day wear.",
        f"Easy to style for {style_t}: pair with shirts, knits, or tees.",
    ]
    if variant == "social":
        base[0] = f"Finally, a panty that does not dig into your stomach when you sit — the {waist_t} gives a flattering fit."
        base[1] = f"The {fabric} drapes beautifully and still looks polished after a full day at the office."
    elif variant == "promo":
        base[0] = "Limited promo this week — S–XL stock is going fast. Check the size chart before checkout."
    return base


def _women_description(language: str, variant: str, product: Product) -> str:
    """女裤描述：结构固定为 腰型/版型/面料/工艺/内裆/卖点/SKU。"""
    raw_waist = _value(product, "waist_type", "高腰")
    waist_meta = WAIST_TYPE.get(raw_waist, WAIST_TYPE["高腰"])
    # zh 在 WAIST_TYPE 里没有对应键，直接用识别出的中文腰型，避免回落成“高腰”。
    waist = (
        raw_waist if raw_waist in WAIST_TYPE else "高腰"
    ) if language == "zh" else waist_meta.get(language, raw_waist)
    fit = FIT.get(_value(product, "fit", "直筒"), {}).get(language, "直筒")
    raw_fabric = _value(product, "fabric", "西装面料")
    fabric = FABRIC.get(raw_fabric, {}).get(language, raw_fabric)
    raw_craft = _value(product, "craft", "压线")
    raw_gusset = _value(product, "gusset", "纯棉裆")
    raw_craft = "其他" if raw_craft in {"Other", "other", "OTHER"} else raw_craft
    raw_gusset = "其他" if raw_gusset in {"Other", "other", "OTHER"} else raw_gusset
    craft = CRAFT_W.get(raw_craft, {}).get(language, raw_craft)
    gusset = GUSSET.get(raw_gusset, {}).get(language, raw_gusset)
    style = STYLE_W.get(_value(product, "style", "通勤"), {}).get(language, "通勤")
    points = ("、" if language == "zh" else ", ").join(
        _selling_points(product, language)
    )
    sku = product.sku
    raw_fit = _value(product, "fit", "三角裤")
    noun_zh = "丁字裤" if "丁字" in raw_fit else "平角内裤" if "平角" in raw_fit else "三角裤" if "三角" in raw_fit else "内裤"
    if language == "zh":
        body = (
            f"{waist}{noun_zh}，{fabric}面料，{craft}，{gusset}。"
            f"为久坐和通勤设计：腰头不卷边、不勒腹，版型利落；{points}。SKU {sku}。"
        )
        if variant == "social":
            return "我一直在找一条坐下不用偷偷解扣子的女裤。" + body
        if variant == "promo":
            return body + " 本周限时优惠，下单前先看尺码表。"
        return body
    if language == "id":
        body = (
            f"Celana wanita {waist} {fit}, bahan {fabric}, {craft}, dengan {gusset}. "
            f"Dibuat untuk duduk lama dan gaya {style}: pinggang tidak melipat, tidak menekan perut, dan potongan tetap rapi; {points}. SKU {sku}."
        )
        if variant == "social":
            return "Aku selalu mencari celana yang tidak perlu kukancing ulang saat duduk. " + body
        if variant == "promo":
            return body + " Stok promo terbatas; cek size chart sebelum checkout."
        return body
    if language == "th":
        body = (
            f"กางเกงสตรี{waist} {fit} ผ้า{fabric} งาน{craft} พร้อม{gusset} "
            f"ออกแบบสำหรับนั่งนานและใส่{style}: เอวไม่พับ ไม่รัดพุง ทรงยังเรียบ; {points} SKU {sku}."
        )
        if variant == "social":
            return "ฉันตามหากางเกงที่ไม่ต้องแอบปลดกระดุมเวลานั่งอยู่เสมอ " + body
        if variant == "promo":
            return body + " โปรจำนวนจำกัด เช็กตารางไซซ์ก่อนสั่งซื้อ"
        return body
    body = (
        f"{waist.capitalize()} {fit} brief in {fabric}, finished with {craft} and a {gusset}. "
        f"Built for long sitting days and {style} styling: the waistband will not roll or dig in, and the fit stays clean under clothes; {points}. SKU {sku}."
    )
    if variant == "social":
        return "I kept looking for a panty I would not secretly adjust when I sit down. " + body
    if variant == "promo":
        return body + " Limited promo stock this week — check the size chart before checkout."
    return body


def _women_keywords(language: str, product: Product | None = None) -> list[str]:
    """女裤关键词：品类/腰型/版型/场景，不出现 bra/cup/strap；腰型取 product.waist_type。"""
    raw_waist = _value(product, "waist_type", "高腰") if product is not None else "高腰"
    waist_meta = WAIST_TYPE.get(raw_waist, WAIST_TYPE["高腰"])
    waist_zh = raw_waist if raw_waist in WAIST_TYPE else "高腰"
    if language == "zh":
        return [f"{waist_zh}内裤", "无痕内裤", "通勤内裤", "舒适内裤", "透气内裤", "百搭内裤"]
    if language == "id":
        return [
            f"celana wanita {waist_meta['id']}",
            "celana straight leg",
            "celana kerja wanita",
            "celana jatuh indah",
            "celana nyaman",
            "celana sehari-hari",
        ]
    if language == "th":
        return [
            f"กางเกงสตรี{waist_meta['th']}",
            "กางเกงทรงตรง",
            "กางเกงทำงานสตรี",
            "กางเกงทรงทิ้งตัว",
            "กางเกงใส่สบาย",
            "กางเกงใส่ได้ทุกวัน",
        ]
    return [
        f"{waist_meta['en']} panty",
        "seamless brief",
        "women's underwear",
        "breathable panty",
        "comfortable brief",
        "everyday panty",
    ]


# ==================== 男裤模板（与文胸/女裤完全分开） ====================
# 男裤首版覆盖平角裤/三角裤/运动/宽松四种版型。所有词典都围绕
# 腰型/版型/面料/工艺/前裆/场景，不引用 cup/strap/lace/bust，
# 也不复用女裤词（panty/women），避免平台把男裤判成女裤。

def _men_noun(language: str, fit: str) -> str:
    """把版型翻成“男裤”名词；未知版型回退 Men's Underwear。"""
    if language == "zh":
        return (
            "平角内裤" if "平角" in fit
            else "三角内裤" if "三角" in fit
            else "运动内裤" if "运动" in fit
            else "宽松内裤" if "宽松" in fit
            else "男士内裤"
        )
    if language == "id":
        return "Celana Dalam Pria"
    if language == "th":
        return "กางเกงในบุรุษ"
    noun = MEN_FIT.get(fit, {}).get("en", "men's underwear")
    return f"Men's {noun.title()}" if "men's" not in noun.lower() else noun.title()


def _men_titles(language: str, platform: str, product: Product) -> dict[str, str]:
    """男裤三版标题：按平角/三角/运动/宽松选名词，英文不出现 pants。"""
    fit = _value(product, "fit", "平角裤")
    noun = _men_noun(language, fit)
    if language == "zh":
        titles = {
            "stable": f"{noun} — 透气不勒、U凸囊袋、日常通勤",
            "social": f"这条{noun}坐下不勒 — 立体囊袋，运动通勤都稳",
            "promo": f"最后一批：{noun} — 限时优惠，S–XL 少量库存",
        }
    elif language == "id":
        titles = {
            "stable": f"{noun} — Bernapas, Tidak Menekan, Kantong U-Convex",
            "social": f"{noun} yang Nyaman Saat Duduk — Kantong 3D, Nyaman Seharian",
            "promo": f"Promo Terakhir: {noun} — Stok S–XL Terbatas",
        }
    elif language == "th":
        titles = {
            "stable": f"{noun} — ระบายอากาศ ไม่รัด กระเป๋าทรง U",
            "social": f"{noun}ที่ใส่แล้วไม่รัดเวลานั่ง — กระเป๋า 3D ใส่สบายทั้งวัน",
            "promo": f"โอกาสสุดท้าย: {noun} — ลดพิเศษ จำนวนจำกัด",
        }
    else:
        titles = {
            "stable": f"{noun} — Breathable, No Digging, U-Convex Pouch",
            "social": f"{noun} That Stay Comfortable When You Sit — 3D Pouch, All-Day Support",
            "promo": f"Last Chance: {noun} — Limited S–XL Stock",
        }
    if platform in {"shopee", "lazada"}:
        suffix = {
            "en": " | Breathable Cotton, Supportive Pouch, Everyday",
            "id": " | Katun Bernapas, Kantong Nyaman, Setiap Hari",
            "th": " | ผ้าฝ้ายระบายอากาศ กระเป๋าพยุง ใส่ได้ทุกวัน",
            "zh": "｜透气面料、囊袋支撑、日常百搭",
        }[language]
        return {key: value + suffix for key, value in titles.items()}
    return titles


def _men_bullets(language: str, variant: str, product: Product) -> list[str]:
    """男裤卖点：腰型/版型/面料/工艺/前裆/场景，五项事实各一条。"""
    waist = _value(product, "waist_type", "中腰")
    fit = _value(product, "fit", "平角裤")
    raw_fabric = _value(product, "fabric", "棉/氨纶")
    fabric = MEN_FABRIC.get(raw_fabric, {}).get(language, raw_fabric)
    other_fabric = raw_fabric in {"其他", "Other", "other", "OTHER"}
    raw_craft = _value(product, "craft", "包边")
    raw_gusset = _value(product, "gusset", "U凸")
    raw_craft = "其他" if raw_craft in {"Other", "other", "OTHER"} else raw_craft
    raw_gusset = "其他" if raw_gusset in {"Other", "other", "OTHER"} else raw_gusset
    craft = MEN_CRAFT.get(raw_craft, {}).get(language, raw_craft)
    gusset = MEN_GUSSET.get(raw_gusset, {}).get(language, raw_gusset)
    style = MEN_STYLE.get(_value(product, "style", "休闲"), {}).get(language, "休闲")
    waist_t = WAIST_TYPE.get(waist, {}).get(language, waist)

    if language == "zh":
        base = [
            f"{waist_t}{_men_noun('zh', fit)}，腰头不卷边、坐下不勒。",
            f"{fabric}面料，吸湿透气，久坐也不闷。",
            f"{craft} + {gusset}前裆，立体分片，活动不压迫。",
            f"{style}场景，通勤、健身、居家都能穿。",
        ]
        if variant == "social":
            base[0] = "终于找到一条坐下不勒的男士内裤，立体囊袋真的稳。"
            base[1] = f"{fabric}透气不闷，通勤健身都能穿。"
        elif variant == "promo":
            base[0] = "本周限时优惠，S–XL 少量库存，先看尺码表再下单。"
        if other_fabric:
            base[1] = "面料成分以洗标为准，下单前请核对洗标。"
        return base
    if language == "id":
        base = [
            f"{waist_t.capitalize()} {MEN_FIT.get(fit, {}).get('id', fit)} — pinggang tidak melipat dan tidak menekan saat duduk.",
            f"Bahan {fabric} menyerap keringat dan tetap bernapas seharian.",
            f"{craft} dengan {gusset}, potongan 3D yang nyaman untuk aktivitas.",
            f"Cocok untuk gaya {style}; mudah dipadukan dengan celana kerja, jeans, atau celana sport.",
        ]
        if variant == "social":
            base[0] = "Akhirnya celana dalam pria yang tidak menekan saat duduk — kantong 3D benar-benar nyaman."
            base[1] = f"Bahan {fabric} bernapas, cocok untuk kerja maupun gym."
        elif variant == "promo":
            base[0] = "Promo minggu ini, stok S–XL terbatas. Cek size chart sebelum checkout."
        if other_fabric:
            base[1] = "Komposisi bahan sesuai label perawatan; cek label sebelum membeli."
        return base
    if language == "th":
        base = [
            f"ทรง{waist_t} {_men_noun('th', fit)} เอวไม่พับ ไม่รัดเวลานั่ง",
            f"ผ้า{fabric} ระบายอากาศ ใส่ทั้งวันก็ไม่อับ",
            f"งาน{craft} พร้อม{gusset} ทรง 3D เคลื่อนไหวได้อิสระ",
            f"ใส่ได้ทั้ง{style} จับคู่กางเกงทำงาน ยีนส์ หรือกางเกงกีฬา",
        ]
        if variant == "social":
            base[0] = "ในที่สุดก็เจอกางเกงในบุรุษที่ไม่รัดเวลานั่ง — กระเป๋า 3D ใส่สบายจริง"
            base[1] = f"ผ้า{fabric}ระบายอากาศ ใส่ทำงานหรือเข้ายิมก็ได้"
        elif variant == "promo":
            base[0] = "โปรสัปดาห์นี้ จำนวนจำกัด S–XL เช็กตารางไซซ์ก่อนสั่ง"
        if other_fabric:
            base[1] = "ส่วนผสมผ้าตามป้ายดูแล โปรดตรวจสอบป้ายก่อนสั่งซื้อ"
        return base
    fabric_bullet = (
        "Fabric composition as per care label; check the label before purchase."
        if raw_fabric in {"其他", "Other", "other", "OTHER"}
        else f"{fabric[:1].upper() + fabric[1:]} moves moisture away and stays breathable through a long day."
    )
    base = [
        f"{waist_t.capitalize()} {MEN_FIT.get(fit, {}).get('en', fit)} — the waistband will not roll or dig in when you sit.",
        fabric_bullet,
        f"{craft[:1].upper() + craft[1:]} with a {gusset} for a supportive, non-binding fit.",
        f"Easy to style for {style}: pair with a tee, polo, or gym shorts.",
    ]
    if variant == "social":
        base[0] = "Finally, men's underwear that does not dig in when you sit — the 3D pouch actually stays comfortable."
        base[1] = f"The {fabric} is breathable enough for work and the gym."
    elif variant == "promo":
        base[0] = "Limited promo this week — S–XL stock is going fast. Check the size chart before checkout."
    return base


def _men_description(language: str, variant: str, product: Product) -> str:
    """男裤描述：腰型/版型/面料/工艺/前裆/场景/卖点/SKU。"""
    waist = WAIST_TYPE.get(_value(product, "waist_type", "中腰"), {}).get(language, "中腰")
    fit_raw = _value(product, "fit", "平角裤")
    fit = MEN_FIT.get(fit_raw, {}).get(language, fit_raw)
    raw_fabric = _value(product, "fabric", "棉/氨纶")
    fabric = MEN_FABRIC.get(raw_fabric, {}).get(language, raw_fabric)
    other_fabric = raw_fabric in {"其他", "Other", "other", "OTHER"}
    raw_craft = _value(product, "craft", "包边")
    raw_gusset = _value(product, "gusset", "U凸")
    raw_craft = "其他" if raw_craft in {"Other", "other", "OTHER"} else raw_craft
    raw_gusset = "其他" if raw_gusset in {"Other", "other", "OTHER"} else raw_gusset
    craft = MEN_CRAFT.get(raw_craft, {}).get(language, raw_craft)
    gusset = MEN_GUSSET.get(raw_gusset, {}).get(language, raw_gusset)
    points = ("、" if language == "zh" else ", ").join(
        _selling_points(product, language)
    )
    sku = product.sku
    noun = _men_noun(language, fit_raw)
    if language == "zh":
        fabric_part = "面料成分以洗标为准" if other_fabric else f"{fabric}面料"
        body = (
            f"{noun}，{waist}腰，{fit}版型，{fabric_part}，{craft}，{gusset}前裆。"
            f"为久坐、通勤和运动设计：腰头不卷边、不勒腹，立体囊袋减少压迫；{points}。SKU {sku}。"
            "请测量腰围和臀围；中国广东普宁制造。"
        )
        if variant == "social":
            return "我一直在找一条坐下不用偷偷调整的男士内裤。" + body
        if variant == "promo":
            return body + " 本周限时优惠，下单前先看尺码表。"
        return body
    if language == "id":
        fabric_part = "komposisi bahan sesuai label perawatan" if other_fabric else f"bahan {fabric}"
        body = (
            f"{noun} {waist} {fit}, {fabric_part}, {craft}, dengan {gusset}. "
            f"Dibuat untuk duduk lama, kerja, dan olahraga: pinggang tidak melipat, tidak menekan perut, dan kantong 3D mengurangi tekanan; {points}. SKU {sku}."
            " Ukur pinggang dan pinggul; buatan Tiongkok."
        )
        if variant == "social":
            return "Aku selalu mencari celana dalam pria yang tidak perlu dirapikan diam-diam saat duduk. " + body
        if variant == "promo":
            return body + " Stok promo terbatas; cek size chart sebelum checkout."
        return body
    if language == "th":
        fabric_part = "ส่วนผสมผ้าตามป้ายดูแล" if other_fabric else f"ผ้า{fabric}"
        body = (
            f"{noun} เอว{waist} ทรง{fit} {fabric_part} งาน{craft} พร้อม{gusset} "
            f"ออกแบบสำหรับนั่งนาน ทำงาน และออกกำลังกาย: เอวไม่พับ ไม่รัดพุง กระเป๋า 3D ลดการกดทับ; {points} SKU {sku}."
            " วัดรอบเอวและสะโพก; ผลิตในจีน"
        )
        if variant == "social":
            return "ฉันตามหากางเกงในบุรุษที่ไม่ต้องแอบปรับเวลานั่งอยู่เสมอ " + body
        if variant == "promo":
            return body + " โปรจำนวนจำกัด เช็กตารางไซซ์ก่อนสั่งซื้อ"
        return body
    fabric_clause = (
        "fabric composition as per care label"
        if raw_fabric in {"其他", "Other", "other", "OTHER"}
        else f"made from {fabric}"
    )
    body = (
        f"{noun} in a {waist} cut, {fabric_clause}, finished with {craft} and a {gusset}. "
        f"Built for long sitting days, work, and training: the waistband will not roll or dig in, and the 3D pouch reduces pressure; {points}. SKU {sku}."
        " Measure your waist and hip; Asian sizing; made in China."
    )
    if variant == "social":
        return "I kept looking for men's underwear I would not secretly adjust when I sit down. " + body
    if variant == "promo":
        return body + " Limited promo stock this week — check the size chart before checkout."
    return body


def _men_keywords(language: str) -> list[str]:
    """男裤关键词：男士/平角/三角/透气/囊袋，不出现 bra/panty/women。"""
    if language == "zh":
        return ["男士内裤", "平角内裤", "三角内裤", "透气内裤", "囊袋内裤", "舒适内裤"]
    if language == "id":
        return [
            "celana dalam pria",
            "boxer brief pria",
            "celana dalam breathable",
            "celana dalam kantong",
            "celana dalam nyaman",
            "celana dalam sehari-hari",
        ]
    if language == "th":
        return [
            "กางเกงในบุรุษ",
            "บ็อกเซอร์บุรุษ",
            "กางเกงในระบายอากาศ",
            "กางเกงในมีกระเป๋า",
            "กางเกงในใส่สบาย",
            "กางเกงในใส่ทุกวัน",
        ]
    return [
        "men's underwear",
        "boxer briefs",
        "breathable mens underwear",
        "pouch underwear",
        "comfortable mens briefs",
        "everyday mens underwear",
    ]
