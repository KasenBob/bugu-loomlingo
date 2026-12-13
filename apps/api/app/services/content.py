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

from typing import Any

from app.config import get_settings
from app.models import Product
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
    "蕾丝/网纱": {"en": "Lace / Mesh", "id": "Lace / Mesh", "th": "ลูกไม้ / ตาข่าย"},
    "其他": {"en": "soft stretch fabric", "id": "bahan stretch lembut", "th": "ผ้ายืดนุ่ม"},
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
    raw = _value(product, "selling_points", "聚拢 / 不勒 / 透气 / 无痕")
    parts = [part.strip() for part in raw.replace("、", "/").split("/") if part.strip()]
    return [SELLING.get(part, {}).get(language, part) for part in parts]


# 按 语言×平台 生成三版标题：TikTok 短、Shopee 中、Lazada 长，
# 模板标题就带平台后缀（"Shopee 热卖"等），这样模板和模型版风格接近，
# 用户切换模型时不会觉得是两个产品。
def _titles(language: str, platform: str) -> dict[str, str]:
    """
    按语言与平台给出三版本标题（稳转化/社交/促销）。

    参数：language —— 目标语言；platform —— 平台 key（决定字数上限）。
    返回：dict：stable/social/promo 三条标题。
    回退：不抛异常，未知语言回落英文。
    流程：第3步 生成内容（模板标题来源）。
    """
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
def _keywords(language: str) -> list[str]:
    """
    按语言给出搜索关键词列表。

    参数：language —— 目标语言。
    返回：list[str]。
    回退：未知语言回落英文；不抛异常。
    流程：第3步 生成内容。
    """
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
    if product is not None and isinstance(product.attributes, dict):
        rows = product.attributes.get("size_chart")
        if isinstance(rows, list):
            clean: list[dict[str, str]] = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                values = {key: str(row.get(key, "")).strip() for key in ("size", "underbust", "bust")}
                if all(values.values()):
                    clean.append(values)
            if clean:
                return clean
    return DEFAULT_SIZE_CHART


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
    titles = _titles(language, platform)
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
        "keywords": _keywords(language),
        "size_chart": _size_chart(product),
        "fabric": raw_fabric if language == "zh" else FABRIC.get(raw_fabric, {}).get(
            language, raw_fabric
        ),
        "care": {
            "en": "Hand wash cold · Do not bleach · Line dry",
            "id": "Cuci tangan air dingin · Jangan pakai pemutih · Keringkan dengan diangin-anginkan",
            "th": "ซักมือน้ำเย็น · ห้ามใช้สารฟอกขาว · ตากในที่ร่ม",
            "zh": "冷水手洗 · 不可漂白 · 阴凉处晾干",
        }[language],
        "scores": scores,
        "variant_previews": previews,
        "sources": sources or SOURCES,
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
) -> dict[str, Any]:
    """
    生成内容总入口：有 DeepSeek 就先走模型，失败或未配置时回落模板。

    参数：product —— 商品；platform/language/variant —— 目标；
          sources —— RAG 检索片段；rag —— 检索元信息。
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
        )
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
