"""TikTok Shop 平台规则加载与判定。

【输入】generation（platform、content、product.attributes、product.images）。
【输出】平台规则检查项、适用规则 id、来源清单、平台分；供 ComplianceOut 使用。
【外部 API】无。只读本地 JSON，离线可跑，不把网络故障带进合规检查。
【六步位置】第 4 步「合规检查」：TikTok 平台规则是**只读参考层**
        （reference_only=true），通用 8 条规则仍由 compliance.py /
        compliance_llm.py 负责。合规 2.0 起平台规则不参与 export_allowed、
        workflow 或导出/套图闸门；缺数据/计算失败也不阻断通用流程。
【规则文件】优先 docs/平台规则/tiktok.rules.json（仓库根），
        部署时可用 app/data/platform_rules/tiktok.rules.json 副本。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.services.auto_evidence import AUTO_EVIDENCE_MIN_CONFIDENCE

logger = logging.getLogger(__name__)

PLATFORM = "tiktok"

# 与通用 8 条规则保持一致的 fallback 清单；非 TikTok 平台在响应里
# 明确标注 generic，不冒充 TikTok 官方规则。
GENERIC_RULE_IDS = [
    "COMPOSITION",
    "SIZE_CHART",
    "ORIGIN",
    "IMAGE",
    "CLAIM_EFFICACY",
    "ABSOLUTE",
    "PROMO",
    "IP",
]

# 区分“字段根本不存在/未采集”（missing）与“明确为空列表/空字符串”（empty）。
# 两者在 t75 契约里走不同的语义，不能混成同一个 None。
_MISSING = object()

# rule_id 前缀 → 现有 8 类的中文分类，前端按 category 分组时不用改。
_CATEGORY_BY_PREFIX = {
    "TIKTOK-COMPOSITION": "成分与洗护",
    "TIKTOK-SIZE": "尺码换算",
    "TIKTOK-ORIGIN": "原产地/认证",
    "TIKTOK-IMAGE": "图片合规",
    "TIKTOK-CLAIM": "功效宣称",
    "TIKTOK-ABSOLUTE": "绝对化用语",
    "TIKTOK-PROMO": "促销规则",
    "TIKTOK-IP": "知识产权",
    "TIKTOK-TITLE": "基础信息",
    "TIKTOK-DESC": "基础信息",
}

_PERCENT_RE = re.compile(r"(\d{1,3})\s*%")
_UNIT_RE = re.compile(
    r"(?:^|[^a-z])(cm|in|inch|inches|kg|lb|lbs|litre|liter|l|ml)(?:[^a-z]|$)",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[A-Za-z0-9]+")


def _rule_paths() -> tuple[Path, Path]:
    repo_root = Path(__file__).resolve().parents[3]
    return (
        repo_root / "docs" / "平台规则" / "tiktok.rules.json",
        Path(__file__).resolve().parents[1] / "data" / "platform_rules" / "tiktok.rules.json",
    )


@lru_cache(maxsize=1)
def _load() -> tuple[dict[str, Any] | None, str, str]:
    """返回 (规则 JSON, 平台版本号, 规则文件路径)；读不到时返回 (None, '', '')。"""
    for path in _rule_paths():
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        schema = str(data.get("schema_version") or "1.0.0")
        verified = str(data.get("last_verified") or data.get("generated_at") or "unknown")
        return data, f"{PLATFORM}-{schema}-{verified}", str(path)
    return None, "", ""


def platform_rules_version() -> str:
    """平台规则版本号；不拿通用 0.3.1-llm 冒充。"""
    data, version, _ = _load()
    return version if data else ""


@lru_cache(maxsize=1)
def platform_rule_ids() -> frozenset[str]:
    data, _, _ = _load()
    if not data:
        return frozenset()
    return frozenset(
        str(item.get("rule_id") or item.get("check_id"))
        for item in [*(data.get("rules") or []), *(data.get("supplemental_checks") or [])]
        if item.get("rule_id") or item.get("check_id")
    )


def is_platform_rule(rule_id: str) -> bool:
    return rule_id in platform_rule_ids()


def _as_text(value: Any) -> str:
    if value is None or value is _MISSING:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "\n".join(_as_text(item) for item in value)
    if isinstance(value, dict):
        # 属性对象可能长成 {"value": "..."}；优先取 value；其余字典把值摊平，
        # 避免 JSONB（如结构化证书）因没有 value 键而无限递归。
        if "value" in value:
            return _as_text(value.get("value"))
        return "\n".join(
            _as_text(item)
            for key, item in value.items()
            if str(key) not in {"confidence", "score", "bbox", "coordinates"}
        )
    return str(value)


def _attribute(product: Any, key: str) -> Any:
    attrs = getattr(product, "attributes", None)
    if not isinstance(attrs, dict):
        return None
    if key in attrs:
        return attrs[key]
    items = attrs.get("items")
    if isinstance(items, dict) and key in items:
        return items.get(key)
    # t76 把品牌/地区等从 attributes 提升成 Product 列（见 t75 数据契约）；
    # 旧数据/旧测试仍可能把同名字段放在 attributes 里，所以先查 JSON 再查列。
    return getattr(product, key, None)



def _auto_analysis(product: Any) -> dict[str, Any] | None:
    """返回 Product.visual_analysis 中由自动分析写出的对象（source=ai）。"""
    analysis = getattr(product, "visual_analysis", None)
    if isinstance(analysis, dict) and analysis.get("source") == "ai":
        return analysis
    return None


def _auto_confidence(analysis: dict[str, Any]) -> float:
    """读取自动证据置信度；脏数据/字符串按 0 处理，绝不默认成高置信。"""
    value = analysis.get("confidence")
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number > 1:
        number = number / 100 if number <= 100 else 1.0
    return max(0.0, min(1.0, number))


def _auto_usable(ctx: _Context) -> bool:
    """自动证据只有 source=ai 且置信度达到阈值才参与规则判定。"""
    analysis = _auto_analysis(ctx.product)
    if analysis is None:
        return False
    return _auto_confidence(analysis) >= AUTO_EVIDENCE_MIN_CONFIDENCE


def _auto_features(ctx: _Context) -> dict[str, Any] | None:
    """返回可用的自动视觉 feature；低置信/手工 visual_analysis 一律返回 None。"""
    if ctx.product is None or not _auto_usable(ctx):
        return None
    analysis = _auto_analysis(ctx.product)
    return analysis if isinstance(analysis, dict) else None


def _auto_ocr(ctx: _Context) -> str:
    """自动 OCR 文本；只有可用自动证据才返回，否则空串交给手工/跳过。"""
    if ctx.product is None or not _auto_usable(ctx):
        return ""
    analysis = _auto_analysis(ctx.product)
    return _as_text(analysis.get("ocr_text")) if analysis else ""


def _image_status(ctx: _Context, data_id: str) -> str:
    """图片证据三态：低置信自动结果按 missing，手工输入保留 available 回退。"""
    product = ctx.product
    if product is None:
        return "missing"
    analysis = _auto_analysis(product)
    if data_id == "image.visual_analysis":
        if analysis is not None:
            return "available" if _auto_usable(ctx) else "missing"
        return _value_status(getattr(product, "visual_analysis", None))
    current = getattr(product, "ocr_text", None)
    current_text = _as_text(current)
    if current_text:
        if analysis is not None and current_text == _as_text(analysis.get("ocr_text")):
            return "available" if _auto_usable(ctx) else "missing"
        # 与自动 OCR 不同：视为用户手工修订，优先且不受低置信影响。
        return "available"
    if analysis is not None and _auto_usable(ctx) and _as_text(analysis.get("ocr_text")):
        return "available"
    return _value_status(current)


class _Context:
    """一次判定所需的只读上下文；字段取值集中在这里，规则函数不碰 ORM。"""

    def __init__(self, generation: Any) -> None:
        self.generation = generation
        self.content: dict[str, Any] = generation.content or {}
        self.product = getattr(generation, "product", None)
        self.text = "\n".join(
            _as_text(self.content.get(key))
            for key in ("title", "description", "bullets", "keywords")
        )
        # 快照 generation 的 market_region 优先；旧快照/旧库为空时回退商品或 GLOBAL。
        self.region = str(
            getattr(generation, "market_region", None)
            or getattr(self.product, "market_region", None)
            or "GLOBAL"
        ).upper()
        images = getattr(self.product, "images", None) if self.product is not None else None
        try:
            self.images = list(images) if images is not None else None
        except Exception:  # noqa: BLE001  # pragma: no cover -  detached ORM 的极端情况
            self.images = None
        # 商品主图挂在 products.image_url，不一定有 ProductImage 行；
        # 统计图片数量时把它当作第 1 张，否则老商品会被误判“没有主图”。
        if not self.images and self.product is not None and getattr(self.product, "image_url", None):
            self.images = [self.product]
        self.category = str(getattr(self.product, "garment_type", "") or "")

    def videos(self) -> Any:
        """返回视频数据；数据源未提供返回 _MISSING，显式空列表才是“明确无视频”。

        t75 契约里 video.list 是独立数据源（后续可迁 products_videos 表）；
        t76 过渡期先支持 content.videos，其次汇总 ProductImage.video_meta。
        t81 曾把旧数据没有视频字段当成“明确无视频”，会把“没采集”误判为 pass；
        t118 修正为：只有显式 `videos=[]` 才按 empty_data_semantics pass，
        数据源缺失（_MISSING）进入 skipped/manual。
        """
        if "videos" in self.content:
            value = self.content.get("videos")
            return _MISSING if value is None else value
        metas: list[Any] = []
        for image in self.images or []:
            meta = getattr(image, "video_meta", None)
            if isinstance(meta, dict) and meta:
                # 一个 video_meta 可能放单条视频，也可能是 {"videos": [...]}。
                nested = meta.get("videos")
                metas.extend(nested if isinstance(nested, list) else [meta])
        return metas if metas else _MISSING

    def value(self, field: str) -> Any:
        field = field.strip()
        if field == "videos":
            return self.videos()
        if field in {"title", "description", "bullets", "keywords", "fabric", "care", "size_chart"}:
            return self.content.get(field)
        if field == "brand":
            return (
                self.content.get("brand")
                if "brand" in self.content
                else getattr(self.product, "brand", None)
            )
        if field == "certifications":
            return (
                self.content.get("certifications")
                if "certifications" in self.content
                else getattr(self.product, "certifications", None)
            )
        if field == "images":
            return self.images
        if field == "images.text":
            if self.product is None:
                return None
            current = getattr(self.product, "ocr_text", None)
            analysis = _auto_analysis(self.product)
            if analysis is not None:
                auto_text = _as_text(analysis.get("ocr_text"))
                if _as_text(current):
                    # 用户手工改过 OCR（与自动文本不同）时优先手工，不被自动结果覆盖；
                    # 若仍等于自动文本但置信度低，则视作不可用，交人工。
                    if _as_text(current) != auto_text:
                        return current
                    return current if _auto_usable(self) else None
                if _auto_usable(self) and auto_text:
                    return auto_text
                return None
            return current
        if field == "images.visual_analysis":
            if self.product is None:
                return None
            analysis = _auto_analysis(self.product)
            if analysis is not None:
                return analysis if _auto_usable(self) else None
            return getattr(self.product, "visual_analysis", None)
        if field == "skus.sizes":
            return self.content.get("skus") or getattr(self.product, "skus", None)
        if field.startswith("attributes."):
            return _attribute(self.product, field.split(".", 1)[1])
        if field == "attributes":
            return getattr(self.product, "attributes", None)
        return self.content.get(field)

    def text_of(self, fields: str) -> str:
        values: list[str] = []
        for field in str(fields).split(","):
            value = self.value(field.strip())
            if value is None or value is _MISSING:
                continue
            text = _as_text(value)
            if text:
                values.append(text)
        return "\n".join(values)

    def rows(self) -> list[dict[str, Any]]:
        value = self.content.get("size_chart")
        return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _value_status(value: Any) -> str:
    """把任意字段值归为 available / empty / missing。"""
    if value is _MISSING or value is None:
        return "missing"
    if isinstance(value, str) and not value.strip():
        return "empty"
    if isinstance(value, (list, tuple, dict, set)) and len(value) == 0:
        return "empty"
    return "available"


def _video_items(ctx: _Context) -> list[Any] | None:
    value = ctx.videos()
    if value is _MISSING or value is None:
        return None
    if isinstance(value, dict):
        value = [value]
    return value if isinstance(value, list) else None


def _evidence_value(ctx: _Context, key: str) -> Any:
    """t76 过渡期证据字段：授权文件落 Product 列，其余先放 attributes。"""
    product = ctx.product
    if product is None:
        return None
    if key == "authorization_documents":
        value = getattr(product, "brand_authorization_document", None)
        return value if value not in (None, "") else _attribute(product, key)
    return _attribute(product, key)


def _price_value(ctx: _Context, key: str) -> Any:
    product = ctx.product
    if product is None:
        return None
    return getattr(product, key, None)


def _data_status(ctx: _Context, data_id: str) -> str:
    """读取 t75 data_requirements 的 data_id 并返回三态。"""
    data_id = data_id.strip()
    if data_id.startswith("content."):
        key = data_id.split(".", 1)[1]
        if key not in ctx.content:
            return "missing"
        return _value_status(ctx.content.get(key))
    if data_id in {"product.garment_type"}:
        value = getattr(ctx.product, "garment_type", None)
        return _value_status(value)
    if data_id in {"product.attributes"}:
        return _value_status(getattr(ctx.product, "attributes", None))
    if data_id.startswith("product.attributes."):
        return _value_status(
            _attribute(ctx.product, data_id.split("product.attributes.", 1)[1])
        )
    if data_id.startswith("product."):
        # t88：product.origin_country / product.imported_goods 直接读 Product 列；
        # 列还没填时回退旧 attributes，兼容 t76 已录入的老数据。
        attr = data_id.split(".", 1)[1]
        value = getattr(ctx.product, attr, None)
        if value is None and attr in {"origin_country", "imported_goods"}:
            value = _attribute(ctx.product, attr)
        return _value_status(value)
    if data_id == "skus.sizes":
        value = ctx.content.get("skus")
        if value is None:
            value = getattr(ctx.product, "skus", None)
        cs = ctx.content.get("size_chart")
        if value is None and cs is not None:
            value = cs
        return _value_status(value)
    if data_id == "image.list":
        return _value_status(ctx.images)
    if data_id in {"image.width", "image.height"}:
        images = ctx.images
        if not images:
            return "empty" if images == [] else "missing"
        attr = "width" if data_id == "image.width" else "height"
        values = [getattr(image, attr, None) for image in images]
        if all(value not in (None, 0) for value in values):
            return "available"
        return "missing"
    if data_id in {"image.ocr_text", "image.visual_analysis"}:
        return _image_status(ctx, data_id)
    if data_id.startswith("video."):
        items = _video_items(ctx)
        if items is None:
            return "missing"
        if not items:
            return "empty"
        if data_id == "video.list" or data_id == "video.count":
            return "available"
        if data_id == "video.size_bytes":
            if all(isinstance(item, dict) and item.get("size_bytes") is not None for item in items):
                return "available"
            return "missing"
        if data_id == "video.visual_analysis":
            if any(isinstance(item, dict) and item.get("visual_analysis") is not None for item in items):
                return "available"
            return "missing"
    if data_id in {"certifications", "qualifications", "test_reports", "award_documents", "authorization_documents"}:
        if data_id == "certifications":
            value = ctx.content.get("certifications") if "certifications" in ctx.content else getattr(ctx.product, "certifications", None)
        else:
            value = _evidence_value(ctx, data_id)
        return _value_status(value)
    if data_id.startswith("pricing."):
        field = {
            "pricing.currency": "currency",
            "pricing.list_price": "price",
            "pricing.sale_price": "sale_price",
            "pricing.shipping_fee": "shipping_fee",
            "pricing.tax": "tax",
            "pricing.market_reference": "market_reference_price",
            "pricing.historical_price": "price_history",
            "pricing.activity_record": "activity_record",
        }.get(data_id)
        if not field:
            return "missing"
        return _value_status(_price_value(ctx, field))
    if data_id.startswith("brand."):
        field = {
            "brand.name": "brand",
            "brand.authorized": "brand_authorized",
            "brand.authorization_document": "brand_authorization_document",
        }.get(data_id)
        return _value_status(getattr(ctx.product, field, None) if field else None)
    if data_id == "store.name":
        return _value_status(_attribute(ctx.product, "store_name"))
    # t88 卖家资料：优先读 Product 列，兼容未同步的旧 attributes.contact_links。
    store_fields = {
        "store.contact_name": "contact_name",
        "store.contact_phone": "contact_phone",
        "store.contact_email": "contact_email",
        "store.contact_address": "contact_address",
        "store.response_time": "response_time",
    }
    if data_id in store_fields:
        return _value_status(getattr(ctx.product, store_fields[data_id], None))
    if data_id == "store.contact_links":
        legacy = _attribute(ctx.product, "contact_links")
        if legacy is not None:
            return _value_status(legacy)
        values = [
            getattr(ctx.product, field, None)
            for field in (
                "contact_name",
                "contact_phone",
                "contact_email",
                "contact_address",
                "response_time",
            )
        ]
        return _value_status([value for value in values if value])
    return _value_status(ctx.value(data_id))


def _semantic(value: Any, default: str = "skipped") -> str:
    """t75 semantics 的值可能是 'hit'，也可能是 'hit（中文说明）'。"""
    if value is None:
        return default
    text = str(value).strip().lower()
    if text.startswith("hit"):
        return "hit"
    if text.startswith("pass"):
        return "pass"
    if text.startswith("skipped"):
        return "skipped"
    return default


def _missing_semantic(rule: dict[str, Any], data_id: str) -> str:
    mapping = rule.get("missing_data_semantics") or {}
    if isinstance(mapping, dict) and data_id in mapping:
        return _semantic(mapping[data_id])
    return "skipped"


def _empty_semantic(rule: dict[str, Any], data_id: str) -> str | None:
    mapping = rule.get("empty_data_semantics") or {}
    if isinstance(mapping, dict) and data_id in mapping:
        return _semantic(mapping[data_id])
    return None


def _conditional_pass(rule: dict[str, Any], ctx: _Context) -> bool:
    """条件式规则：触发条件不成立时直接 pass，不要求证据/价格数据。"""
    mapping = rule.get("empty_data_semantics") or {}
    if not isinstance(mapping, dict):
        return False
    condition = rule.get("condition") or {}
    for key, value in mapping.items():
        if _semantic(value) != "pass":
            continue
        if key not in {"claim", "price_claim"}:
            if _data_status(ctx, str(key)) == "empty":
                return True
            continue
        pattern = (
            condition.get("claim_pattern")
            or condition.get("price_claim_pattern")
            or condition.get("pattern")
            or ""
        )
        if not pattern:
            continue
        field = str(condition.get("field") or "title,description,bullets")
        text = ctx.text_of(field)
        if not re.search(str(pattern), text, re.IGNORECASE):
            return True
    return False


_CERT_CATEGORY_ALIASES = {
    "beauty": "beauty_and_personal_care_cosmetics",
    "cosmetics": "beauty_and_personal_care_cosmetics",
    "beauty_and_personal_care": "beauty_and_personal_care_cosmetics",
    "supplements": "consumer_health_supplements",
    "health_supplements": "consumer_health_supplements",
    "food": "food_and_beverages",
    "beverages": "food_and_beverages",
    "食品": "food_and_beverages",
    "化妆品": "beauty_and_personal_care_cosmetics",
    "保健品": "consumer_health_supplements",
}

# 这些字段由人工录入/审核或外部系统提供，缺失时应明确提示“人工未提供”。
_MANUAL_DATA_IDS = {
    "image.ocr_text",
    "image.visual_analysis",
    "video.list",
    "video.count",
    "video.size_bytes",
    "video.visual_analysis",
    "store.name",
    "certifications",
    "qualifications",
    "test_reports",
    "award_documents",
    "authorization_documents",
    "brand.name",
    "brand.authorized",
    "brand.authorization_document",
}

# 可以由卖家在商品资料里补录、而不是“人工无法提供”的字段。
# 缺失时仍进 skipped，但原因写“未提供（可补录）”，导出硬闸门会要求先补齐。
_SUPPLEMENTABLE_DATA_IDS = {
    "product.origin_country",
    "product.imported_goods",
    "store.contact_name",
    "store.contact_phone",
    "store.contact_email",
    "store.contact_address",
    "store.response_time",
    "pricing.market_reference",
    "pricing.historical_price",
    "pricing.activity_record",
}

_DATA_LABELS = {
    "image.list": "商品图片",
    "image.width": "图片宽度",
    "image.height": "图片高度",
    "image.ocr_text": "图片 OCR 文字",
    "image.visual_analysis": "图片视觉分析",
    "video.list": "视频列表",
    "video.count": "视频数量",
    "video.size_bytes": "视频大小",
    "video.visual_analysis": "视频视觉分析",
    "skus.sizes": "SKU 尺码",
    "product.attributes": "商品属性",
    "product.attributes.material": "商品材质",
    "product.attributes.origin_country": "原产国",
    "product.attributes.imported_goods": "进口商品字段",
    "product.origin_country": "原产国",
    "product.imported_goods": "进口商品字段",
    "product.garment_type": "商品品类",
    "store.name": "店铺名",
    "store.contact_links": "店铺联系方式/站外链接",
    "store.contact_name": "卖家联系人",
    "store.contact_phone": "卖家联系电话",
    "store.contact_email": "卖家邮箱",
    "store.contact_address": "卖家联系地址",
    "store.response_time": "回复时效",
    "pricing.currency": "币种",
    "pricing.list_price": "标价",
    "pricing.sale_price": "促销价",
    "pricing.shipping_fee": "运费",
    "pricing.tax": "税费",
    "pricing.market_reference": "市场参考价",
    "pricing.historical_price": "历史价",
    "pricing.activity_record": "活动记录",
    "certifications": "认证/注册证明",
    "qualifications": "资质证明",
    "test_reports": "检测报告",
    "award_documents": "获奖证明",
    "authorization_documents": "授权文件",
    "brand.name": "品牌名",
    "brand.authorized": "品牌授权状态",
    "brand.authorization_document": "品牌授权文件",
}

_PROMO_OPTIONAL_IDS = {
    "pricing.market_reference",
    "pricing.historical_price",
    "pricing.activity_record",
}
_PROMO_SIGNAL_RE = re.compile(
    r"(?i)(%\s*off|\bsale\b|discount|free\s+shipping|limited\s+time|flash\s+sale|"
    r"best\s+price|lowest\s+price|price\s+match|cheapest|save\s|compare\s+at|"
    r"促销|折扣|限时|特价|优惠|活动|包邮|秒杀|原价|最低价|满减|买一送一)"
)


def _promo_signal(ctx: _Context) -> bool:
    """内容里是否有促销/价格宣称；无促销时价格历史/市场参考/活动记录不强制。"""
    if str(getattr(ctx.generation, "variant", "") or "").lower() == "promo":
        return True
    return bool(_PROMO_SIGNAL_RE.search(ctx.text))


def _required_cert_category(rule: dict[str, Any], ctx: _Context) -> str | None:
    """按 required_by_category 判断商品是否属于受管制品类；普通服装返回 None。"""
    condition = rule.get("condition") or {}
    mapping = condition.get("required_by_category") or {}
    if not isinstance(mapping, dict) or not mapping:
        return None
    candidates: list[Any] = [ctx.category]
    if ctx.product is not None:
        candidates.extend(
            [
                _attribute(ctx.product, "category"),
                _attribute(ctx.product, "garment_type"),
            ]
        )
    for raw in candidates:
        text = _as_text(raw).strip().lower().replace("-", "_").replace(" ", "_")
        if not text:
            continue
        key = _CERT_CATEGORY_ALIASES.get(text, text)
        if key in mapping:
            return key
    return None


_CERT_PLACEHOLDER_RE = re.compile(
    r"^(?:none|null|n/?a|unknown|pending|todo|tbd|unverified|无|暂无|无认证|未认证|"
    r"未提供|待定|待补充|待审核|无效|过期|已过期|已撤销|作废)$",
    re.IGNORECASE,
)
_CERT_INVALID_TEXT_RE = re.compile(
    r"(已过期|已失效|过期|已撤销|已作废|作废|无效|吊销|挂起|驳回|"
    r"expired|revoked|invalid|suspended|rejected|inactive|cancelled|canceled)",
    re.IGNORECASE,
)
_CERT_INVALID_STATUSES = {
    "expired",
    "revoked",
    "invalid",
    "rejected",
    "suspended",
    "inactive",
    "cancelled",
    "canceled",
    "pending",
    "unverified",
    "draft",
    "过期",
    "已过期",
    "已撤销",
    "无效",
    "已失效",
    "吊销",
    "挂起",
    "驳回",
    "未生效",
    "待审核",
}
_CERT_DATE_KEYS = (
    "expires_on",
    "expires_at",
    "expiry_date",
    "valid_until",
    "valid_to",
    "expiration_date",
)
_CERT_META_KEYS = {
    "status",
    "state",
    "valid",
    "is_valid",
    "verified",
    *_CERT_DATE_KEYS,
}
_CERT_REQUIRED_ALIASES: dict[str, tuple[str, ...]] = {
    "bpom": ("bpom",),
    "spp-irt": (r"spp[\s\-_]*irt", r"(?<![a-z0-9])pirt(?![a-z0-9])"),
    "psat": (r"(?<![a-z0-9])psat(?![a-z0-9])",),
    "product_registration_number": (
        r"product[\s_\-]*registration[\s_\-]*(?:number|no\.?)",
        "产品注册号",
        "注册证号",
        "注册号",
        "备案号",
    ),
}
_CERT_CLAIM_ALIASES: dict[str, tuple[str, ...]] = {
    "BPOM": ("bpom",),
    "SPP-IRT": ("spp-irt", "sppirt", "pirt"),
    "PIRT": ("spp-irt", "sppirt", "pirt"),
    "PSAT": ("psat",),
    "HALAL": ("halal", "清真"),
    "SNI": ("sni",),
    "FDA": ("fda",),
    "GMP": ("gmp",),
    "ISO": ("iso",),
    "OEKO-TEX": ("oeko-tex", "oekotex", "oeko tex"),
    "EWG": ("ewg",),
}
_CERT_GENERIC_CLAIMS = {"认证", "注册证", "备案号"}


def _parse_cert_date(value: Any) -> date | None:
    """解析证书到期日；支持 YYYY-MM-DD / YYYY/MM/DD 及带时间的 ISO 文本。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    match = re.match(r"^\s*(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", str(value))
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _cert_entry_text(entry: Any) -> str:
    if isinstance(entry, str):
        return entry.strip()
    if isinstance(entry, dict) and "value" not in entry:
        # 兼容 {"BPOM": "123"}：键本身也是证书类型，必须参与 token 匹配。
        return "\n".join(
            f"{key} {_as_text(value)}".strip() for key, value in entry.items()
        ).strip()
    return _as_text(entry).strip()


def _cert_field_meaningful(value: Any) -> bool:
    if value is None or value is False:
        return False
    text = _as_text(value).strip()
    if not text or _CERT_PLACEHOLDER_RE.fullmatch(text):
        return False
    return not bool(_CERT_INVALID_TEXT_RE.search(text))


def _cert_dict_valid(entry: dict[str, Any]) -> bool:
    """结构化证书：状态无效、已过期或缺少可识别字段时不作为有效证据。"""
    for key in ("valid", "is_valid", "verified"):
        if key in entry and entry.get(key) is False:
            return False
    status = entry.get("status", entry.get("state"))
    if status is not None:
        status_text = _as_text(status).strip().lower()
        if status_text and (
            status_text in _CERT_INVALID_STATUSES
            or bool(_CERT_INVALID_TEXT_RE.search(status_text))
        ):
            return False
    for key in _CERT_DATE_KEYS:
        raw = entry.get(key)
        if raw in (None, ""):
            continue
        parsed = _parse_cert_date(raw)
        if parsed is None or parsed < date.today():
            return False
    identity_keys = (
        "certificate",
        "credential",
        "cert_no",
        "number",
        "registration_number",
        "registration_no",
        "certificate_number",
        "evidence_url",
        "document_url",
        "url",
        "file",
    )
    if any(_cert_field_meaningful(entry.get(key)) for key in identity_keys):
        return True
    # 兼容 {"BPOM": "123"} 这类以证书名为键的对象。
    return any(
        _cert_field_meaningful(key) and _cert_field_meaningful(value)
        for key, value in entry.items()
        if str(key) not in _CERT_META_KEYS
        and str(key) not in {"cert_type", "type", "name", "title"}
    )


def _cert_scalar_valid(entry: Any) -> bool:
    text = _cert_entry_text(entry)
    if not text or _CERT_PLACEHOLDER_RE.fullmatch(text):
        return False
    if _CERT_INVALID_TEXT_RE.search(text):
        return False
    return bool(re.search(r"[A-Za-z0-9\u4e00-\u9fff]", text))


def _cert_entries(value: Any) -> list[Any]:
    """把 string/list/dict 形式的 certifications 统一成条目列表。"""
    if value is None or value is _MISSING:
        return []
    if isinstance(value, dict):
        for key in ("items", "certifications", "records", "documents"):
            inner = value.get(key)
            if isinstance(inner, (list, tuple)):
                return _cert_entries(inner)
        return [value]
    if isinstance(value, (list, tuple, set)):
        entries: list[Any] = []
        for item in value:
            if isinstance(item, (list, tuple)):
                entries.extend(_cert_entries(item))
            else:
                entries.append(item)
        return entries
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        parts = [part.strip() for part in re.split(r"[\n;；、]+", text) if part.strip()]
        return parts or [text]
    return [value]


def _cert_valid_evidence(value: Any, require_valid: bool) -> list[str]:
    evidence: list[str] = []
    for entry in _cert_entries(value):
        text = _cert_entry_text(entry)
        if not text:
            continue
        if require_valid:
            valid = _cert_dict_valid(entry) if isinstance(entry, dict) else _cert_scalar_valid(entry)
            if not valid:
                continue
        evidence.append(text)
    return evidence


def _cert_claim_tokens(text: str, pattern: str) -> list[str]:
    if not pattern or not text:
        return []
    try:
        matches = re.finditer(pattern, text, re.IGNORECASE)
    except re.error:
        return []
    tokens: list[str] = []
    seen: set[str] = set()
    for match in matches:
        token = (match.group(0) or "").strip()
        key = token.upper()
        if token and key not in seen:
            seen.add(key)
            tokens.append(token)
    return tokens


def _compact_cert_text(text: Any) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", _as_text(text).lower())


def _cert_claim_supported(token: str, evidence_texts: list[str]) -> bool:
    """判断一个认证/资质宣称是否有有效证书证据支持（别名兼容 BPOM/PIRT 等）。"""
    key = token.strip().upper()
    if key in _CERT_GENERIC_CLAIMS:
        return bool(evidence_texts)
    aliases = _CERT_CLAIM_ALIASES.get(key, (key.lower(),))
    compact_evidence = [_compact_cert_text(text) for text in evidence_texts]
    for alias in aliases:
        needle = _compact_cert_text(alias)
        if needle and any(needle in evidence for evidence in compact_evidence):
            return True
    return False


def _required_cert_matches(evidence: str, token: str) -> bool:
    """有效证书文本是否覆盖 required_by_category 指定的一个 token。"""
    key = token.strip().lower()
    patterns = _CERT_REQUIRED_ALIASES.get(key)
    if patterns is None:
        escaped = re.escape(key)
        if re.fullmatch(r"[a-z0-9 ._/\-]+", key):
            patterns = (rf"(?<![a-z0-9]){escaped}(?![a-z0-9])",)
        else:
            patterns = (escaped,)
    for pattern in patterns:
        try:
            if re.search(pattern, evidence, re.IGNORECASE):
                return True
        except re.error:
            continue
    return False


def _missing_detail(missing_ids: list[str]) -> tuple[str, list[str], dict[str, str], dict[str, str]]:
    labels = {data_id: _DATA_LABELS.get(data_id, data_id) for data_id in missing_ids}
    manual = [data_id for data_id in missing_ids if data_id in _MANUAL_DATA_IDS]
    reasons = {
        data_id: (
            "人工未提供"
            if data_id in manual
            else "未提供（可补录）"
            if data_id in _SUPPLEMENTABLE_DATA_IDS
            else "字段未提供或尚未自动采集"
        )
        for data_id in missing_ids
    }
    parts = "、".join(f"{data_id}（{labels[data_id]}）" for data_id in missing_ids)
    if manual:
        manual_names = "、".join(labels[data_id] for data_id in manual)
        detail = (
            f"缺少必需数据：{parts}；其中 {manual_names} 无法自动获取，当前为人工未提供，"
            "请补录或人工复核；暂无法自动判定，已转人工复核（不是通过）。"
        )
    else:
        detail = f"缺少必需数据：{parts}；暂无法自动判定，已转人工复核（不是通过）。"
    return detail, manual, labels, reasons


def _hit_is_trustworthy(rule: dict[str, Any], ctx: _Context, incomplete: dict[str, str]) -> bool:
    """有字段缺失时，哪些规则的“实际命中”仍然可信、不该降级为 skipped。

    - 文本类 regex/长度/IP：规则只要读到任意文案就能判命中；
    - composition_format：成分字段本身已就绪，命中可信；
    - claim_requires_evidence / unverifiable：命中本质是“有宣称但缺证据”，
      缺的恰好是证据字段时只能 skipped（不能伪造 hit，也不能 pass）；
    - 其余结构化规则一律按 missing_data_semantics 处理。
    """
    kind = str((rule.get("condition") or {}).get("type") or "")
    if kind in {"regex", "length", "word_count", "ip_infringement"}:
        condition = rule.get("condition") or {}
        if kind == "regex" and condition.get("require_verifiable_reference"):
            # 价格/比价宣称命中了，但历史价/活动记录缺失时只能 skipped，
            # 不能把“有宣称”直接判成虚假/违规（t75 契约）。
            return not bool(
                {"pricing.list_price", "pricing.historical_price", "pricing.activity_record"}
                & set(incomplete)
            )
        return True
    if kind in {"image_count", "image_dimension", "video_limits"}:
        return True
    if kind == "composition_format" and "content.fabric" not in incomplete:
        return True
    if kind == "brand_authorization" and not (
        {"brand.name", "brand.authorized"} & set(incomplete)
    ):
        return True
    return kind == "required_certifications" and "certifications" not in incomplete


def _category(rule: dict[str, Any]) -> str:
    category = str(rule.get("category") or "")
    if category:
        return category
    rule_id = str(rule.get("rule_id") or rule.get("check_id") or "")
    for prefix, name in _CATEGORY_BY_PREFIX.items():
        if rule_id.startswith(prefix):
            return name
    return "平台规则"


def _rule_id(rule: dict[str, Any]) -> str:
    return str(rule.get("rule_id") or rule.get("check_id") or "")


def _location(rule: dict[str, Any]) -> str:
    condition = rule.get("condition") or {}
    field = condition.get("field") or condition.get("fields")
    return str(field or "listing")


def _percentages(text: str) -> list[int]:
    return [int(value) for value in _PERCENT_RE.findall(text)]


def _size_values(ctx: _Context) -> str:
    return " ".join(
        _as_text(value)
        for row in ctx.rows()
        for value in row.values()
    )


def _has_unit(ctx: _Context) -> bool:
    # 应用内尺码表默认单位就是 cm；数字区间（如 62–66）也按 cm 处理，
    # 否则所有历史商品都会被误判“缺单位”。
    values = _size_values(ctx)
    if _UNIT_RE.search(values) or _UNIT_RE.search(ctx.text):
        return True
    if not ctx.rows():
        return False
    numeric = [
        value
        for row in ctx.rows()
        for key, value in row.items()
        if str(key).lower() != "size"
    ]
    return bool(numeric) and all(
        re.fullmatch(r"\s*\d+(?:\.\d+)?(?:\s*[-–—~]\s*\d+(?:\.\d+)?)?\s*", _as_text(value))
        for value in numeric
    )


def _size_keys(ctx: _Context) -> set[str]:
    return {str(key).lower() for row in ctx.rows() for key in row}


def _measurement_aliases(measure: str) -> tuple[str, ...]:
    aliases = {
        "waist": ("waist", "腰围", "w"),
        "hip": ("hip", "臀围", "h"),
        "bust": ("bust", "chest", "胸围"),
        "underbust": ("underbust", "band", "下胸围", "围带"),
        "cup_size": ("cup", "cup size", "罩杯"),
        "rise": ("rise", "前档", "裆深"),
        "inseam": ("inseam", "内长"),
        "garment_length": ("garment_length", "衣长", "length", "裤长"),
    }
    return aliases.get(measure, (measure,))


def _has_measure(keys: set[str], names: list[str] | tuple[str, ...]) -> bool:
    for name in names:
        for alias in _measurement_aliases(name):
            if any(alias == key or alias in key for key in keys):
                return True
    return False


_COMPOSITION_MATERIAL_TERMS = (
    "cotton", "polyester", "nylon", "spandex", "elastane", "wool", "silk", "linen",
    "rayon", "viscose", "modal", "acrylic", "leather", "cashmere", "polyamide",
    "棉", "涤纶", "聚酯", "锦纶", "尼龙", "氨纶", "羊毛", "真丝", "桑蚕丝", "亚麻",
    "粘胶", "莫代尔", "腈纶", "羊绒", "真皮", "皮革", "网纱", "蕾丝",
)
_PRIMARY_SECONDARY_RE = re.compile(
    r"(?:\bprimary\b|\bsecondary\b|\bmain\s+(?:component|fabric|material)\b|"
    r"\bminor\s+(?:component|fabric|material)\b|主成分|次成分|主料|辅料|主/次|主次|"
    r"第一成分|第二成分|主要成分|次要成分)",
    re.IGNORECASE,
)


def _flatten_composition_strings(value: Any) -> list[str]:
    """把 fabric / attributes 里可能嵌套的字符串摊平，跳过置信度等数字噪声。"""
    if value is None or value is _MISSING:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            out.extend(_flatten_composition_strings(item))
        return out
    if isinstance(value, dict):
        out = []
        for key, item in value.items():
            if str(key).lower() in {"confidence", "score", "bbox", "coordinates"}:
                continue
            out.extend(_flatten_composition_strings(item))
        return out
    return []


_COMPOSITION_ATTR_KEYS = {
    "fabric",
    "material",
    "composition",
    "shell",
    "lining",
    "filling",
    "padding",
    "trim",
}


def _composition_attr_strings(attributes: Any) -> list[str]:
    """只读取成分相关字段，避免 style.evidence 中的“面料”误当分层证据。"""
    if not isinstance(attributes, dict):
        return []
    out: list[str] = []
    for key, value in attributes.items():
        if key in {"items", "attributes"} and isinstance(value, dict):
            out.extend(_composition_attr_strings(value))
        elif key in _COMPOSITION_ATTR_KEYS:
            out.extend(_flatten_composition_strings(value))
    return out


def _composition_layers(rule: dict[str, Any], ctx: _Context) -> tuple[str, str, str] | None:
    """COMPOSITION-003：识别多材质是否按面料/里料/填充或主次成分标注。

    - 单材质（或无法识别出多个材质）不误报；
    - 出现两层以上关键词（shell/lining/filling/面料/里料/填充）或主/次成分，
      说明已经分层/区分主次，通过；
    - 多材质且没有分层/主次，但给出了两个以上百分比（如 95% cotton, 5% spandex），
      百分比本身已区分主次，通过；
    - 多材质且只是并列（cotton and polyester）→ warn 并给可执行建议。
    """
    condition = rule.get("condition") or {}
    fabric = _as_text(ctx.value("fabric")).strip()
    attrs = getattr(ctx.product, "attributes", None)
    attr_texts = _composition_attr_strings(attrs)
    text = "\n".join([fabric, *attr_texts]).lower()
    if not text.strip():
        return None
    layer_keywords = [
        str(item).lower() for item in condition.get("layer_keywords") or [] if str(item).strip()
    ]
    layer_hits = {kw for kw in layer_keywords if kw in text}
    if layer_hits or _PRIMARY_SECONDARY_RE.search(text):
        return ("pass", f"符合 TikTok 平台规则：{str(rule.get('title') or _rule_id(rule))}", "保持当前写法。")
    material_hits = {term for term in _COMPOSITION_MATERIAL_TERMS if re.search(
        rf"(?<![a-z]){re.escape(term)}(?![a-z])", text
    )}
    # 没有识别出多个材质时（如只写“soft stretch fabric”），不能臆断为多材质。
    if len(material_hits) < 2:
        return ("pass", f"符合 TikTok 平台规则：{str(rule.get('title') or _rule_id(rule))}", "保持当前写法。")
    # 至少两个不同百分比说明已区分主次比例（95% cotton / 5% spandex）。
    if len(_PERCENT_RE.findall(text)) >= 2:
        return ("pass", f"符合 TikTok 平台规则：{str(rule.get('title') or _rule_id(rule))}", "保持当前写法。")
    return (
        str(rule.get("level") or "warn"),
        "检测到多种材质（" + "、".join(sorted(material_hits)) + "）并列，但未按主/次成分或面料/里料/填充分层标注。",
        "请按“面料/里料/填充”逐层标注，或至少写明主成分/次成分及占比，例如“面料：95% 棉、5% 氨纶；里料：100% 涤纶”。",
    )


_VISUAL_FEATURE_LABELS = {
    "blur": "图片模糊",
    "pixelation": "图片像素化",
    "obstruction_by_sticker_or_watermark": "贴纸/水印遮挡商品",
    "product_obscured": "商品被遮挡",
    "accessories_not_included": "出现未随商品附赠的配件",
    "items_not_delivered": "出现不随单交付的物品",
    "misleading_before_after_comparison": "误导性前后对比",
    "misleading_effect_exaggeration": "夸大效果图",
    "untrue_omission": "遗漏重要信息",
}


def _evaluate_rule(rule: dict[str, Any], ctx: _Context) -> tuple[str, str, str] | None:
    """返回 (level, message, suggestion)；None 表示当前数据不足以判定，跳过。"""
    condition = rule.get("condition") or {}
    kind = str(condition.get("type") or "")
    rule_id = _rule_id(rule)
    title = str(rule.get("title") or rule_id)

    def hit(message: str | None = None, suggestion: str | None = None) -> tuple[str, str, str]:
        return (
            str(rule.get("level") or "warn"),
            message or str(rule.get("message") or title),
            suggestion or str(rule.get("suggestion") or "请按平台规则修改后重试。"),
        )

    def passed() -> tuple[str, str, str]:
        return ("pass", f"符合 TikTok 平台规则：{title}", "保持当前写法。")

    if kind == "composition_layers":
        return _composition_layers(rule, ctx)

    if kind == "image_visual_rules":
        features = _auto_features(ctx)
        if features is None:
            return None
        main_cfg = condition.get("main_image") or {}
        gallery_cfg = condition.get("gallery") or {}
        problems: list[str] = []
        missing: list[str] = []

        background = str(features.get("background") or "").lower()
        if not background or background == "unknown":
            missing.append("主图背景")
        elif background not in {"white", "solid_white", "solid_color", "pure_color"}:
            problems.append("主图背景不是纯色")

        coverage = features.get("product_coverage_percent")
        if isinstance(coverage, (int, float)) and not isinstance(coverage, bool):
            min_coverage = int(
                (main_cfg.get("product_coverage_min_percent") or {}).get("default", 60)
            )
            if coverage < min_coverage:
                problems.append(f"商品占画面 {int(coverage)}%，不足 {min_coverage}%")
        else:
            missing.append("商品占画面比例")

        flag_rules = [
            ("front_view_in_entirety", "主图未完整展示正面", "主图正面完整性"),
            ("not_cropped", "主图商品被裁切", "主图完整度"),
            ("color_image", "图片不是彩色", "图片彩色度"),
        ]
        if main_cfg.get("must_show_front_view_in_entirety") is not None or gallery_cfg:
            for feature, problem, label in flag_rules:
                value = features.get(feature)
                if value is True:
                    continue
                if value is False:
                    problems.append(problem)
                else:
                    missing.append(label)

        gallery_flags = [
            ("must_be_high_quality", "high_quality", "图片清晰度不足"),
            ("each_image_different_angle", "different_angles", "多张图未展示不同角度"),
            ("no_duplicate_same_angle", "no_duplicate_same_angle", "多张图角度重复"),
        ]
        for config_key, feature, problem in gallery_flags:
            if not gallery_cfg.get(config_key):
                continue
            value = features.get(feature)
            if value is True:
                continue
            if value is False:
                problems.append(problem)
            else:
                missing.append(problem)

        if problems:
            return hit("自动视觉识别：" + "；".join(problems))
        if missing:
            return None
        return passed()

    if kind == "image_content_rules":
        features = _auto_features(ctx)
        if features is None:
            return None
        forbid = [str(item) for item in condition.get("forbid") or []]
        hits = [item for item in forbid if features.get(item) is True]
        if hits:
            labels = "、".join(_VISUAL_FEATURE_LABELS.get(item, item) for item in hits)
            return hit(f"自动视觉识别命中：{labels}。")
        if condition.get("require_authentic_product_reflection"):
            authentic = features.get("authentic_product_reflection")
            if authentic is False:
                return hit("自动视觉识别：图片中的商品与文案/实际交付不一致或含误导性对比。")
            if authentic is None:
                return None
        if any(features.get(item) is None for item in forbid):
            return None
        return passed()

    if kind == "cross_field_consistency":
        features = _auto_features(ctx)
        if features is None:
            return None
        consistent = features.get("consistent_with_listing")
        if consistent is True:
            return passed()
        if consistent is False:
            return hit("自动视觉识别：图片与标题/描述/属性/规格存在不一致。")
        return None

    if kind == "regex":
        text = ctx.text_of(str(condition.get("field") or ""))
        if not text:
            return None
        pattern = str(condition.get("pattern") or "")
        if not pattern:
            return None
        if condition.get("exclude_pattern") and re.search(
            str(condition["exclude_pattern"]), text, re.IGNORECASE
        ):
            return passed()
        return hit() if re.search(pattern, text, re.IGNORECASE) else passed()

    if kind == "length":
        field = str(condition.get("field") or "title")
        text = _as_text(ctx.value(field))
        minimum = int(condition.get("min") or 0)
        maximum = condition.get("max")
        if minimum and len(text) < minimum:
            return hit()
        if maximum is not None and len(text) > int(maximum):
            return hit()
        return passed()

    if kind == "word_count":
        field = str(condition.get("field") or "description")
        text = _as_text(ctx.value(field))
        minimum = int(condition.get("min") or 0)
        count = len(_WORD_RE.findall(text))
        if count == 0 and text.strip():
            count = len(re.findall(r"[\u4e00-\u9fff]", text))
        return hit() if count < minimum else passed()

    if kind == "composition_format":
        fabric = _as_text(ctx.value("fabric"))
        if not fabric.strip():
            return hit()
        terms = [str(item).lower() for item in condition.get("fiber_terms") or []]
        if condition.get("require_fiber_term") and not any(term in fabric.lower() for term in terms):
            return hit()
        percentages = _percentages(fabric)
        if condition.get("require_percent") and not percentages:
            return hit()
        if percentages:
            total = sum(percentages)
            low = int(condition.get("percent_sum_min") or 0)
            high = int(condition.get("percent_sum_max") or 999)
            if not low <= total <= high:
                return hit()
        return passed()

    if kind == "material_claim_consistency":
        text = ctx.text_of(str(condition.get("fields") or "title,description,fabric"))
        pattern = str(condition.get("claim_pattern") or "")
        if not pattern or not re.search(pattern, text, re.IGNORECASE):
            return passed()
        spec = " ".join(
            _as_text(ctx.value(str(field)))
            for field in condition.get("spec_fields") or []
        ).lower()
        claim = re.search(pattern, text, re.IGNORECASE)
        claim_text = claim.group(0).lower() if claim else ""
        if not spec.strip():
            return hit()
        for term in ("cotton", "cashmere", "silk", "leather", "organic"):
            if term in claim_text and term not in spec:
                return hit()
        if "100" in claim_text and not re.search(r"100\s*%", spec):
            return hit()
        return passed()

    if kind == "required_field":
        field = str(condition.get("field") or "size_chart")
        if field == "size_chart":
            if not ctx.rows():
                return hit()
            if condition.get("require_units") and not _has_unit(ctx):
                return hit()
            return passed()
        value = ctx.value(field)
        if condition.get("require_non_empty") and not _as_text(value).strip():
            return hit()
        return passed()

    if kind == "required_measurements":
        if not ctx.rows():
            return None
        keys = _size_keys(ctx)
        if ctx.category in {"women_panty", "men_panty"}:
            required = ["waist", "hip"]
            if not all(_has_measure(keys, [name]) for name in required):
                return hit()
        elif ctx.category == "bra" and not _has_measure(keys, ["underbust", "bust"]):
            return hit()
        return passed()

    if kind == "size_chart_coverage":
        if not ctx.rows():
            return None
        lowered = ctx.text.lower()
        for phrase in condition.get("forbid_phrases") or []:
            if str(phrase).lower() in lowered:
                return hit()
        return passed()

    if kind == "attribute_consistency":
        origin = (
            _attribute(ctx.product, "origin_country")
            or getattr(ctx.product, "origin_country", None)
            or _attribute(ctx.product, "country_of_origin")
        )
        if not _as_text(origin).strip():
            return hit()
        origin_text = _as_text(origin).lower()
        for value in getattr(ctx.product, "attributes", {}).get("items", {}).values() if isinstance(getattr(ctx.product, "attributes", None), dict) else []:
            if isinstance(value, dict) and str(value.get("value", "")).lower() == "china":
                origin_text = "china"
        description = _as_text(ctx.content.get("description")).lower()
        if "made in" in description and origin_text and origin_text not in description:
            return hit()
        return passed()

    if kind == "attribute_equals":
        value = _as_text(
            _attribute(ctx.product, "imported_goods")
            or getattr(ctx.product, "imported_goods", None)
        ).strip()
        if not value:
            return None
        allowed = [str(item) for item in condition.get("allowed_values") or []]
        return passed() if value in allowed else hit()

    if kind == "image_dimension":
        images = ctx.images
        if not images:
            return None
        min_w = int(condition.get("min_width") or 0)
        min_h = int(condition.get("min_height") or 0)
        checked = 0
        for image in images:
            width = getattr(image, "width", None)
            height = getattr(image, "height", None)
            if not width or not height:
                continue
            checked += 1
            if int(width) < min_w or int(height) < min_h:
                return hit()
        return passed() if checked else None

    if kind == "image_count":
        images = ctx.images
        if images is None:
            return None
        maximum = int(condition.get("max_count") or 99)
        if condition.get("require_main_image") and not images:
            return hit()
        if len(images) > maximum:
            return hit()
        if condition.get("require_square"):
            for image in images:
                width = getattr(image, "width", None)
                height = getattr(image, "height", None)
                if width and height and abs(float(width) / float(height) - 1) > 0.02:
                    return hit()
        return passed()

    if kind == "video_limits":
        videos = _video_items(ctx)
        if videos is None or not videos:
            return None
        maximum = int(condition.get("max_count") or 99)
        if len(videos) > maximum:
            return hit()
        limit_map = condition.get("max_size_mb_by_region") or {}
        limit_mb = float(limit_map.get(ctx.region) or limit_map.get("GLOBAL") or 5)
        max_bytes = limit_mb * 1024 * 1024
        for video in videos:
            if (
                isinstance(video, dict)
                and video.get("size_bytes") is not None
                and float(video["size_bytes"]) > max_bytes
            ):
                return hit()
        return passed()

    if kind == "brand_authorization":
        brand = _as_text(ctx.value("brand")).strip()
        if not brand:
            return passed()
        authorized = getattr(ctx.product, "brand_authorized", None)
        if authorized is False:
            return hit()
        if authorized is True and getattr(ctx.product, "brand_authorization_document", None):
            return passed()
        return None

    if kind == "required_certifications":
        category = _required_cert_category(rule, ctx)
        require_valid = bool(condition.get("require_valid_document"))
        evidence_texts = _cert_valid_evidence(ctx.value("certifications"), require_valid)
        claim_pattern = str(condition.get("claim_pattern") or "")
        claim_fields = str(condition.get("claim_fields") or "title,description,bullets")
        claim_tokens = _cert_claim_tokens(ctx.text_of(claim_fields), claim_pattern)
        unsupported_claims: list[str] = []
        if claim_tokens and condition.get("require_evidence_for_claim", True):
            unsupported_claims = [
                token
                for token in claim_tokens
                if not _cert_claim_supported(token, evidence_texts)
            ]
        if category is None:
            # 普通服装（bra/women_panty/men_panty 等）不要求提交证书；
            # 但如果标题/描述出现 BPOM/认证等宣称，仍必须有有效证据支持。
            return hit() if unsupported_claims else passed()
        mapping = condition.get("required_by_category") or {}
        required = [str(item) for item in mapping.get(category) or []]
        if required:
            matched = any(
                _required_cert_matches(evidence, token)
                for evidence in evidence_texts
                for token in required
            )
            if not matched:
                return hit()
        elif not evidence_texts:
            return hit()
        if unsupported_claims:
            return hit()
        return passed()

    if kind == "claim_requires_evidence":
        text = ctx.text_of(str(condition.get("field") or "title,description,bullets"))
        pattern = str(condition.get("claim_pattern") or "")
        if not pattern or not re.search(pattern, text, re.IGNORECASE):
            return passed()
        evidence = " ".join(
            _as_text(_attribute(ctx.product, key))
            for key in condition.get("allowed_evidence_fields") or []
        )
        return passed() if evidence.strip() else hit()

    if kind == "unverifiable_credential_claim":
        text = ctx.text_of(str(condition.get("field") or "title,description,bullets"))
        pattern = str(condition.get("claim_pattern") or "")
        if not pattern or not re.search(pattern, text, re.IGNORECASE):
            return passed()
        evidence = " ".join(
            _as_text(_attribute(ctx.product, key))
            for key in condition.get("allowed_evidence_fields") or []
        )
        return passed() if evidence.strip() else hit()

    if kind == "ip_infringement":
        features = _auto_features(ctx)
        if features is not None:
            has_logo = features.get("logo") is True
            logo_text = _as_text(features.get("brand_logo_text"))
            if has_logo or logo_text:
                product = ctx.product
                authorized = bool(getattr(product, "brand_authorized", None)) and bool(
                    getattr(product, "brand_authorization_document", None)
                )
                if not authorized:
                    where = f"（{logo_text}）" if logo_text else ""
                    return hit(
                        f"自动视觉识别到品牌 logo/标识{where}；请提供品牌授权文件，或移除相关标识后重试。"
                    )
        text = ctx.text_of("title,description,bullets")
        for term in condition.get("forbid_terms") or []:
            if str(term).lower() in text.lower():
                return hit()
        return passed()

    if kind == "price_rules":
        currency = _as_text(_price_value(ctx, "currency")).strip()
        list_price = _price_value(ctx, "price")
        sale_price = _price_value(ctx, "sale_price")
        shipping_fee = _price_value(ctx, "shipping_fee")
        tax = _price_value(ctx, "tax")
        if any(value in (None, "") for value in (currency, list_price, sale_price, shipping_fee, tax)):
            return None
        try:
            list_value = float(list_price)
            sale_value = float(sale_price)
            shipping_value = float(shipping_fee)
            tax_value = float(tax)
        except (TypeError, ValueError):
            return None
        if list_value < 0 or sale_value < 0 or shipping_value < 0 or tax_value < 0:
            return hit("价格/运费/税费不能为负数。")
        if condition.get("require_list_price_gt_sale_price") and sale_value > 0:
            if list_value <= sale_value:
                return hit("促销价不能高于或等于标价，请检查划线价。")
        return passed()

    # 图片视觉、认证、跨字段一致性等需要图片像素/证书数据；
    # 当前请求上下文拿不到时明确跳过，不假装 pass。
    return None


def _check_dict(rule: dict[str, Any], result: tuple[str, str, str]) -> dict[str, Any]:
    level, message, suggestion = result
    return {
        "rule_id": _rule_id(rule),
        "category": _category(rule),
        "level": level,
        "message": message,
        "suggestion": suggestion,
        "location": _location(rule),
        "platform": PLATFORM,
        "source_url": str(rule.get("source_url") or ""),
        "source_title": str(rule.get("source_title") or ""),
        "effective_date": str(rule.get("effective_date") or ""),
        "confidence": str(rule.get("confidence") or ""),
        "applicable": True,
        "skipped": False,
        "missing_fields": [],
        "reference_only": True,
    }


def _evaluate_with_policy(
    rule: dict[str, Any], ctx: _Context
) -> tuple[tuple[str, str, str] | None, list[str], str]:
    """按 t75 missing/empty 契约判定一条规则。

    返回 (result, missing_fields, reason)：
    - result 非 None：生成一条 pass/warn/high 检查；
    - result 为 None：进入 rules_skipped，reason 说明是缺数据还是规则类型尚未实现。
    """
    title = str(rule.get("title") or _rule_id(rule))
    if str((rule.get("condition") or {}).get("type") or "") == "required_certifications" and (
        _required_cert_category(rule, ctx) is None
    ):
        # 非受管制品类不要求证书；但若出现认证宣称却无有效证据，仍按 hit 输出。
        result = _evaluate_rule(rule, ctx)
        if result is not None and result[0] != "pass":
            return result, [], ""
        return (
            (
                "pass",
                f"非受管制品类，不要求提交该类认证：{title}",
                "保持当前写法；如有资质宣称请确保有对应证明。",
            ),
            [],
            "",
        )
    if _conditional_pass(rule, ctx):
        return (
            (
                "pass",
                f"条件不适用，符合 TikTok 平台规则：{title}",
                "保持当前写法。",
            ),
            [],
            "",
        )

    result = _evaluate_rule(rule, ctx)
    required = [str(item) for item in rule.get("requires_data") or []]
    statuses = {data_id: _data_status(ctx, data_id) for data_id in required}
    incomplete = {data_id: status for data_id, status in statuses.items() if status != "available"}

    if not incomplete:
        if result is None:
            return None, [], "rule_not_implemented"
        return result, [], ""

    # 有字段缺失时，只有“已读到的文案/图片确实命中”才保留命中；
    # 证据类规则在证据字段缺失时绝不能伪造 hit 或 pass，只能 skipped。
    if result is not None and result[0] in {"warn", "high"} and _hit_is_trustworthy(rule, ctx, incomplete):
        return result, [], ""

    outcomes: list[tuple[str, str, str]] = []
    for data_id, status in incomplete.items():
        if status == "empty":
            semantic = _empty_semantic(rule, data_id)
            if semantic is None and data_id.startswith("video."):
                semantic = "pass"
            if semantic is None:
                semantic = _missing_semantic(rule, data_id)
        else:
            semantic = _missing_semantic(rule, data_id)
        if data_id in _PROMO_OPTIONAL_IDS and not _promo_signal(ctx):
            # 无促销/价格宣称时，历史价、市场参考价、活动记录不是必需数据。
            semantic = "pass"
        outcomes.append((semantic, data_id, status))

    if any(semantic == "hit" for semantic, _data_id, _status in outcomes):
        return (
            (
                str(rule.get("level") or "warn"),
                str(rule.get("message") or title),
                str(rule.get("suggestion") or "请按平台规则修改后重试。"),
            ),
            [],
            "",
        )
    if any(semantic == "skipped" for semantic, _data_id, _status in outcomes):
        missing_ids = [data_id for semantic, data_id, _status in outcomes if semantic == "skipped"]
        return None, missing_ids, "missing_data"

    if result is not None:
        return result, [], ""
    # 条件式空值（无视频/无宣称）可以作为 pass；但如果规则类型本身尚未实现，
    # 不能因为某个数据源为空就伪造整条 pass。
    return None, [], "rule_not_implemented"


def _not_applicable(rule: dict[str, Any], region: str) -> bool:
    regions = [str(item).upper() for item in rule.get("regions_applicable") or []]
    if region == "GLOBAL" or not regions or "GLOBAL" in regions:
        return False
    return region not in regions


def _manual_review_dicts(generation: Any) -> list[dict[str, Any]]:
    """读取 generation.manual_reviews 关系并序列化成可放进响应的 dict。"""
    rows = getattr(generation, "manual_reviews", None) or []
    try:
        rows = list(rows)
    except Exception:  # noqa: BLE001  # pragma: no cover - detached ORM 极端情况
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        confirmed_at = getattr(row, "confirmed_at", None)
        revoked_at = getattr(row, "revoked_at", None)
        out.append(
            {
                "id": getattr(row, "id", None),
                "generation_id": getattr(row, "generation_id", None),
                "rule_id": getattr(row, "rule_id", None),
                "fields": list(getattr(row, "fields", None) or []),
                "note": getattr(row, "note", None),
                "confirmed_by": getattr(row, "confirmed_by", None),
                "confirmed_by_id": getattr(row, "confirmed_by_id", None),
                "confirmed_at": (
                    confirmed_at.isoformat() if hasattr(confirmed_at, "isoformat") else confirmed_at
                ),
                "status": getattr(row, "status", "confirmed"),
                # t93 撤销/驳回审计：重新确认后仍保留最近一次撤销记录。
                "revoked_by": getattr(row, "revoked_by", None),
                "revoked_at": (
                    revoked_at.isoformat() if hasattr(revoked_at, "isoformat") else revoked_at
                ),
                "review_note": getattr(row, "review_note", None),
            }
        )
    return out


def _manual_review_confirmed(generation: Any, required_rule_ids: list[str]) -> bool:
    """全部 manual-only skipped 规则都有 confirmed 记录才算完成。"""
    required = {str(rule_id) for rule_id in required_rule_ids or []}
    if not required:
        return True
    rows = _manual_review_dicts(generation)
    confirmed = {
        str(row["rule_id"])
        for row in rows
        if row.get("status") == "confirmed" and row.get("rule_id") in required
    }
    return required <= confirmed


def _manual_review_pending(generation: Any, required_rule_ids: list[str]) -> list[str]:
    required = [str(rule_id) for rule_id in required_rule_ids or []]
    confirmed = {
        str(row["rule_id"])
        for row in _manual_review_dicts(generation)
        if row.get("status") == "confirmed"
    }
    return [rule_id for rule_id in required if rule_id not in confirmed]


def evaluate_platform_rules(generation: Any) -> dict[str, Any]:
    """评估 TikTok 规则；返回响应附加字段，不修改原有 8 条 checks。

    t76：GLOBAL/待选不过滤地区；具体市场按 regions_applicable 过滤，
    被过滤的规则进 rules_not_applicable；缺数据/未实现规则进 rules_skipped，
    并用 rules_skipped_details 说明缺哪些 data_id，绝不伪造 pass。
    """
    data, version, _path = _load()
    platform = str(getattr(generation, "platform", "") or "")
    region = str(
        getattr(generation, "market_region", None)
        or getattr(getattr(generation, "product", None), "market_region", None)
        or "GLOBAL"
    ).upper()
    if platform != PLATFORM or not data:
        return {
            "platform": platform or "unknown",
            "platform_checks": [],
            "platform_score": None,
            "platform_export_allowed": None,
            "platform_fallback": True,
            "rules_version": "",
            "rule_sources": [],
            "rules_applied": [],
            "rules_skipped": [],
            "rules_skipped_details": [],
            "rules_not_applicable": [],
            "market_region": region,
            "platform_skipped": 0,
            "manual_review_required": False,
            "manual_fields": [],
            "manual_review_rule_ids": [],
            "manual_review_warning": None,
            "manual_reviews": [],
            "manual_review_confirmed": True,
            "manual_review_pending_rule_ids": [],
            "platform_blocking_skipped": [],
            "platform_error": None,
            "market_region_required": False,
            "reference_only": True,
        }

    if platform == PLATFORM and region == "GLOBAL":
        # t88：TikTok 必须选目标市场。GLOBAL 表示“还没选”，
        # 不能把全量国家规则混在一起判出一个看似合规的结论。
        message = "TikTok 必须选择目标市场（market_region）后再检查，GLOBAL 仅表示待选，不能作为市场使用。"
        return {
            "platform": PLATFORM,
            "platform_checks": [],
            "platform_score": None,
            "platform_export_allowed": False,
            "platform_fallback": False,
            "rules_version": version,
            "rule_sources": [],
            "rules_applied": [],
            "rules_skipped": [],
            "rules_skipped_details": [],
            "rules_not_applicable": [],
            "market_region": region,
            "platform_skipped": 0,
            "manual_review_required": False,
            "manual_fields": [],
            "manual_review_rule_ids": [],
            "manual_review_warning": None,
            "manual_reviews": [],
            "manual_review_confirmed": True,
            "manual_review_pending_rule_ids": [],
            "platform_blocking_skipped": [],
            "platform_error": message,
            "market_region_required": True,
            "reference_only": True,
        }

    ctx = _Context(generation)
    checks: list[dict[str, Any]] = []
    applied: list[str] = []
    skipped: list[str] = []
    skipped_details: list[dict[str, Any]] = []
    not_applicable: list[str] = []
    sources: dict[str, dict[str, Any]] = {}

    for rule in [*(data.get("rules") or []), *(data.get("supplemental_checks") or [])]:
        rule_id = _rule_id(rule)
        if _not_applicable(rule, region):
            not_applicable.append(rule_id)
            continue
        result, missing_ids, reason = _evaluate_with_policy(rule, ctx)
        if result is None:
            skipped.append(rule_id)
            manual_fields: list[str] = []
            field_labels: dict[str, str] = {}
            field_reasons: dict[str, str] = {}
            if reason == "rule_not_implemented":
                detail = "当前后端尚未实现该规则类型的自动判定，已转人工复核。"
            else:
                detail, manual_fields, field_labels, field_reasons = _missing_detail(missing_ids)
            skipped_details.append(
                {
                    "rule_id": rule_id,
                    "platform": PLATFORM,
                    "market_region": region,
                    "reason": reason,
                    "missing_fields": missing_ids,
                    "missing_field_labels": field_labels,
                    "manual_fields": manual_fields,
                    "field_reasons": field_reasons,
                    "detail": detail,
                }
            )
            continue
        applied.append(rule_id)
        checks.append(_check_dict(rule, result))
        source = sources.setdefault(
            str(rule.get("source_url") or ""),
            {
                "source_url": str(rule.get("source_url") or ""),
                "source_title": str(rule.get("source_title") or ""),
                "effective_date": str(rule.get("effective_date") or ""),
                "confidence": str(rule.get("confidence") or ""),
                "platform": PLATFORM,
                "rule_ids": [],
            },
        )
        source["rule_ids"].append(rule_id)

    counts = {"pass": 0, "warn": 0, "high": 0}
    for item in checks:
        counts[item["level"]] += 1
    score = max(0, 100 - counts["warn"] * 6 - counts["high"] * 15)
    # t84 硬闸门：把 skipped 拆成两类。
    # - 仅 manual_fields 缺失（无法自动获取，已标明人工未提供）：允许导出，但必须带 warning；
    # - 混合缺数据 / 未实现规则：阻断导出，绝不默认为通过。
    manual_skipped = [
        item
        for item in skipped_details
        if item.get("reason") == "missing_data"
        and item.get("missing_fields")
        and set(item["missing_fields"]) <= set(item.get("manual_fields") or [])
    ]
    blocking_skipped = [item for item in skipped_details if item not in manual_skipped]
    manual_fields = sorted(
        {field for item in manual_skipped for field in item.get("manual_fields") or []}
    )
    manual_rule_ids = [item["rule_id"] for item in manual_skipped]
    manual_warning = None
    if manual_fields:
        manual_warning = (
            "人工复核项未自动验证：" + "、".join(manual_fields)
            + "（需人工确认；导出仅代表通用 8 条与平台可自动判定规则通过）。"
        )
    platform_allowed = (
        counts["warn"] == 0 and counts["high"] == 0 and not blocking_skipped
    )
    manual_reviews = _manual_review_dicts(generation)
    confirmed_ids = {
        str(row["rule_id"])
        for row in manual_reviews
        if row.get("status") == "confirmed"
    }
    pending_manual = [rule_id for rule_id in manual_rule_ids if rule_id not in confirmed_ids]
    manual_confirmed = not pending_manual
    return {
        "platform": PLATFORM,
        "platform_checks": checks,
        "platform_score": score,
        "platform_export_allowed": platform_allowed,
        "platform_fallback": False,
        "rules_version": version,
        "rule_sources": list(sources.values()),
        "rules_applied": applied,
        "rules_skipped": skipped,
        "rules_skipped_details": skipped_details,
        "rules_not_applicable": not_applicable,
        "market_region": region,
        "platform_skipped": len(skipped),
        "manual_review_required": bool(manual_fields),
        "manual_fields": manual_fields,
        "manual_review_rule_ids": manual_rule_ids,
        "manual_review_warning": manual_warning,
        "manual_reviews": manual_reviews,
        "manual_review_confirmed": manual_confirmed,
        "manual_review_pending_rule_ids": pending_manual,
        "platform_blocking_skipped": [item["rule_id"] for item in blocking_skipped],
        "platform_error": None,
        "market_region_required": False,
        # 合规 2.0：平台规则只作为“平台参考”，不参与 export_allowed/workflow 判定。
        "reference_only": True,
    }


def evaluate_platform_rule(generation: Any, rule_id: str) -> dict[str, Any] | None:
    """单条平台规则；规则不存在返回 None。

    单条接口的 level 仍只能是 pass/warn/high；缺数据时 level=pass 但
    ``skipped=True`` + ``missing_fields`` 明确标注“未自动判定”，
    不把跳过伪装成通过。规则不适用于当前市场时 ``applicable=False``。
    """
    if str(getattr(generation, "platform", "") or "") != PLATFORM:
        return None
    data, _version, _path = _load()
    if not data:
        return None
    rule = next(
        (
            item
            for item in [*(data.get("rules") or []), *(data.get("supplemental_checks") or [])]
            if _rule_id(item) == rule_id
        ),
        None,
    )
    if rule is None:
        return None
    ctx = _Context(generation)
    if ctx.region == "GLOBAL":
        check = _check_dict(
            rule,
            (
                "pass",
                "未选择 TikTok 目标市场（market_region=GLOBAL），无法判断该规则是否适用；未自动判定。",
                "先选择目标市场（ID/TH/MY/VN/PH/US）后再重查。",
            ),
        )
        check.update(applicable=False, skipped=True)
        return check
    if _not_applicable(rule, ctx.region):
        check = _check_dict(
            rule,
            (
                "pass",
                f"该规则不适用于当前市场（{ctx.region}），未执行判定。",
                "切换到对应市场后重新检查。",
            ),
        )
        check.update(applicable=False)
        return check
    result, missing_ids, _reason = _evaluate_with_policy(rule, ctx)
    if result is None:
        if missing_ids:
            missing_text = "、".join(missing_ids)
            message = f"缺少必需数据（{missing_text}），未自动判定；请补齐后重查或人工复核。"
        else:
            message = "当前规则类型尚未实现自动判定，已转人工复核。"
        check = _check_dict(
            rule,
            (
                "pass",
                message,
                "补齐对应字段后重新检查；不要仅凭本条 pass 认为已完全合规。",
            ),
        )
        check.update(skipped=True, missing_fields=missing_ids)
        return check
    return _check_dict(rule, result)


def report_region(generation: Any) -> str:
    """响应里的目标市场：快照优先，其次商品，最后 GLOBAL。"""
    return str(
        getattr(generation, "market_region", None)
        or getattr(getattr(generation, "product", None), "market_region", None)
        or "GLOBAL"
    ).upper()


def attach_platform_fields(generation: Any, result: dict[str, Any]) -> dict[str, Any]:
    """把平台层作为参考信息附加到通用合规结果。

    合规 2.0 起平台规则只读：不修改通用 score/export_allowed，不抛异常。
    平台规则缺失/计算失败时 response 仍返回 reference_only=True 与可读错误，
    通用合规与导出继续工作。
    """
    platform = str(getattr(generation, "platform", "") or "unknown")
    base_version = str(result.get("rules_version") or "")
    if platform == PLATFORM:
        try:
            report = evaluate_platform_rules(generation)
        except Exception:
            logger.exception("platform reference rules failed; keeping generic compliance")
            report = {
                "platform": platform,
                "platform_checks": [],
                "platform_score": None,
                "platform_export_allowed": False,
                "platform_fallback": True,
                "rules_version": "",
                "rule_sources": [],
                "rules_applied": [],
                "rules_skipped": [],
                "rules_skipped_details": [],
                "rules_not_applicable": [],
                "market_region": report_region(generation),
                "platform_skipped": 0,
                "manual_review_required": False,
                "manual_fields": [],
                "manual_review_rule_ids": [],
                "manual_review_warning": None,
                "manual_reviews": [],
                "manual_review_confirmed": True,
                "manual_review_pending_rule_ids": [],
                "platform_blocking_skipped": [],
                "platform_error": "平台规则参考暂不可用，不影响通用合规检查与导出",
                "market_region_required": False,
            }
        version = str(report.get("rules_version") or "")
        if base_version.endswith("-fallback") and version:
            version = f"{version}-fallback"
        result.update(
            platform=platform,
            platform_checks=report["platform_checks"],
            platform_score=report["platform_score"],
            platform_export_allowed=report["platform_export_allowed"],
            platform_fallback=report["platform_fallback"],
            rules_version=version or f"generic-{base_version}",
            rule_sources=report["rule_sources"],
            rules_applied=report["rules_applied"],
            rules_skipped=report["rules_skipped"],
            rules_skipped_details=report.get("rules_skipped_details", []),
            rules_not_applicable=report.get("rules_not_applicable", []),
            market_region=report.get("market_region", report_region(generation)),
            engine_version=base_version,
            platform_skipped=report.get("platform_skipped", len(report["rules_skipped"])),
            manual_review_required=report.get("manual_review_required", False),
            manual_fields=report.get("manual_fields", []),
            manual_review_rule_ids=report.get("manual_review_rule_ids", []),
            manual_review_warning=report.get("manual_review_warning"),
            manual_reviews=report.get("manual_reviews") if "manual_reviews" in report else _manual_review_dicts(generation),
            manual_review_confirmed=report.get(
                "manual_review_confirmed",
                _manual_review_confirmed(generation, report.get("manual_review_rule_ids", [])),
            ),
            manual_review_pending_rule_ids=report.get(
                "manual_review_pending_rule_ids",
                _manual_review_pending(generation, report.get("manual_review_rule_ids", [])),
            ),
            platform_blocking_skipped=report.get("platform_blocking_skipped", []),
            platform_error=report.get("platform_error"),
            market_region_required=report.get("market_region_required", False),
            reference_only=True,
        )
        return result

    result.update(
        platform=platform,
        platform_checks=[],
        platform_score=result.get("score"),
        platform_export_allowed=result.get("export_allowed"),
        platform_fallback=True,
        rules_version=f"generic-{base_version}" if base_version else "generic",
        rule_sources=[],
        rules_applied=GENERIC_RULE_IDS,
        rules_skipped=[],
        rules_skipped_details=[],
        rules_not_applicable=[],
        market_region=report_region(generation),
        engine_version=base_version,
        platform_skipped=0,
        manual_review_required=False,
        manual_fields=[],
        manual_review_rule_ids=[],
        manual_review_warning=None,
        manual_reviews=[],
        manual_review_confirmed=True,
        manual_review_pending_rule_ids=[],
        platform_blocking_skipped=[],
        platform_error=None,
        market_region_required=False,
        reference_only=True,
    )
    return result
