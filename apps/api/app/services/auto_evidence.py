"""自动 OCR / 视觉分析：把商品图片交给 Qwen-VL，产出可追溯的自动证据。

【输入】product（主图 image_url + 可选细节图）；`auto_analyze_product` 直接接收
        ORM 对象，`run_auto_evidence_for_product` 供识别后的后台任务调用。
【输出】写回 products.ocr_text / products.visual_analysis；响应包含
        ocr_text、visual_analysis（扁平化 feature + source/confidence/analyzed_at/
        evidence/cache_key）、confidence、source=ai、evidence。
【外部 API】DashScope Qwen-VL（与识别共用 DASHSCOPE_API_KEY / QWEN_VL_MODEL，
        但使用独立 prompt；不调用识别 prompt）。
【失败回退】没 Key、请求失败、JSON 解析失败 → AutoEvidenceError；
        接口返回 502，识别后的后台任务只记录日志、不写库、不阻塞识别。
        低置信度结果会落库但保留 usable=false，平台规则按 missing/skipped 处理，
        绝不伪造 pass。
【六步位置】第 1 步识别后的旁路增强；平台合规（TikTok）读取这些字段作为
        自动证据，人工输入仍作为回退。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from PIL import Image
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal
from app.models import Product, ProductImage
from app.services.recognition import (
    RecognitionError,
    _extract_message_content,
    _parse_json,
)

logger = logging.getLogger(__name__)

# 低于该置信度的自动证据不参与平台规则判定；仍保留在 DB 中供人工查看/复核。
AUTO_EVIDENCE_MIN_CONFIDENCE = 0.65
PROMPT_VERSION = "auto-evidence-v1"
MAX_DETAIL_IMAGES = 4


class AutoEvidenceError(RuntimeError):
    """自动 OCR/视觉分析失败（无 Key、图片不可读、模型返回非法 JSON 等）。"""


SYSTEM_PROMPT = """你是电商商品图片的合规证据提取员。只描述图片中“看得见”的内容，
不做法律结论、不猜测看不到的品牌/材质/产地。只输出一个 JSON 对象，不要 markdown 围栏。"""


def _build_prompt(product: Product | None) -> str:
    """独立于识别 prompt 的自动证据提示词；只要求合规检查需要的视觉事实。"""
    garment = {
        "bra": "文胸",
        "women_panty": "女裤/内裤",
        "men_panty": "男裤/平角裤",
    }.get(getattr(product, "garment_type", "") or "", "服饰")
    return f"""请分析输入的商品图片（第一张为主图，其余为细节图），这是「{garment}」商品。

只输出一个 JSON 对象，结构如下：
{{
  "ocr_text": "图片中所有可见文字（品牌、logo、成分标、洗标、尺码、原产地、认证、水印等），没有则空字符串",
  "visual_analysis": {{
    "pattern": "图案/纹样描述，没有则空字符串",
    "lace": true/false/null,
    "transparent": true/false/null,
    "exposed_skin": true/false/null,
    "logo": true/false,
    "brand_logo_text": "logo 上的品牌文字，没有则空字符串",
    "watermark": true/false,
    "watermark_text": "水印文字，没有则空字符串",
    "certification_marks": true/false,
    "certification_text": "认证/标识文字，没有则空字符串",
    "text_overlay": true/false,
    "blur": true/false,
    "pixelation": true/false,
    "obstruction_by_sticker_or_watermark": true/false,
    "product_obscured": true/false,
    "accessories_not_included": true/false,
    "items_not_delivered": true/false,
    "misleading_before_after_comparison": true/false,
    "misleading_effect_exaggeration": true/false,
    "untrue_omission": true/false,
    "authentic_product_reflection": true/false/null,
    "consistent_with_listing": true/false/null,
    "background": "white / solid_color / other / unknown",
    "product_coverage_percent": 0-100 的数字,
    "front_view_in_entirety": true/false/null,
    "not_cropped": true/false/null,
    "color_image": true/false,
    "high_quality": true/false,
    "different_angles": true/false/null,
    "origin_text": "可见原产地文字，没有则空字符串",
    "composition_text": "可见成分标文字，没有则空字符串",
    "size_text": "可见尺码文字，没有则空字符串",
    "care_text": "可见洗护文字，没有则空字符串"
  }},
  "summary": "一句话概述你看到的主要视觉特征",
  "confidence": 0.0-1.0 的数字（你对该 JSON 的总体置信度）
}}

规则：
1. 只依据图片像素，不根据文案推测；看不清或不确定就填 null/unknown，不要编造。
2. “水印/贴纸遮挡商品”“模糊/像素化”“暴露”“透明/蕾丝”等是视觉事实，按实际观察填写。
3. logo/水印/认证标识上的文字同时写入 ocr_text，并写入对应 *_text 字段。
4. 如果图片不是商品图或无法判断，confidence 必须低（<0.5）。"""


def _local_path(image_url: str) -> Path | None:
    """把 /media/... 地址解析到 storage_dir 内；远程 URL 返回 None。"""
    if image_url.startswith(("http://", "https://")):
        return None
    settings = get_settings()
    storage = Path(settings.storage_dir).resolve()
    if image_url.startswith("/media/"):
        direct = (storage / image_url.removeprefix("/media/")).resolve()
    else:
        direct = (storage / Path(image_url).name).resolve()
    try:
        direct.relative_to(storage)
    except ValueError as exc:
        raise AutoEvidenceError(f"图片路径不在存储目录内：{image_url}") from exc
    if not direct.is_file():
        raise AutoEvidenceError(f"图片不存在：{image_url}")
    return direct


def _image_to_data_url(image_url: str) -> str:
    """把本地/远程图片压到 1280 长边并转成 data URL（透明图铺白底）。"""
    if image_url.startswith(("http://", "https://")):
        try:
            response = httpx.get(image_url, timeout=30)
            response.raise_for_status()
            raw = response.content
        except Exception as exc:
            raise AutoEvidenceError(f"图片下载失败：{image_url}") from exc
    else:
        path = _local_path(image_url)
        if path is None:
            raise AutoEvidenceError(f"图片地址无效：{image_url}")
        raw = path.read_bytes()

    try:
        image = Image.open(io.BytesIO(raw))
        if image.mode in ("RGBA", "LA"):
            background = Image.new("RGB", image.size, (255, 255, 255))
            background.paste(image, mask=image.split()[-1])
            image = background
        else:
            image = image.convert("RGB")
        image.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=86, optimize=True)
    except Exception as exc:
        raise AutoEvidenceError(f"图片无法解析：{image_url}") from exc
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _select_images(
    db: Session,
    product: Product,
    detail_image_urls: list[str] | None,
) -> list[tuple[str, str]]:
    """主图 + 细节图；未传细节图时取手工上传的 upload 图（最多 2 张）。"""
    selected: list[tuple[str, str]] = []
    seen: set[str] = set()
    if product.image_url:
        selected.append((product.image_url, "main"))
        seen.add(product.image_url)
    if detail_image_urls:
        for url in detail_image_urls[:MAX_DETAIL_IMAGES]:
            if url and url not in seen:
                selected.append((url, "detail"))
                seen.add(url)
    else:
        rows = (
            db.query(ProductImage)
            .filter(
                ProductImage.product_id == product.id,
                ProductImage.source == "upload",
                ProductImage.kind == "upload",
            )
            .order_by(ProductImage.sort_order, ProductImage.created_at)
            .all()
        )
        for row in rows:
            if len([role for _, role in selected if role == "detail"]) >= 2:
                break
            if row.image_url and row.image_url not in seen:
                selected.append((row.image_url, "detail"))
                seen.add(row.image_url)
    if not selected:
        raise AutoEvidenceError("样衣没有图片，无法自动 OCR/视觉分析")
    return selected


def _image_evidence(selected: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """缓存键与响应共用：记录图片地址、角色和本地 mtime（远程图无 mtime）。"""
    evidence: list[dict[str, Any]] = []
    for url, role in selected:
        path = _local_path(url)
        stat = path.stat() if path is not None else None
        evidence.append(
            {
                "image_url": url,
                "role": role,
                "mtime_ns": stat.st_mtime_ns if stat is not None else None,
                "mtime": int(stat.st_mtime) if stat is not None else None,
                "size_bytes": stat.st_size if stat is not None else None,
                "source": "image",
            }
        )
    return evidence


def _cache_key(evidence: list[dict[str, Any]]) -> str:
    """同一 image_url + mtime（+ size/模型/prompt 版本）命中缓存，避免重复扣费。"""
    settings = get_settings()
    payload = {
        "prompt_version": PROMPT_VERSION,
        "model": settings.qwen_vl_model,
        "images": [
            {
                "image_url": item["image_url"],
                "mtime_ns": item["mtime_ns"],
                "size_bytes": item["size_bytes"],
            }
            for item in evidence
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "\n".join(part for part in (_as_text(item) for item in value) if part)
    return str(value)


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "yes", "y", "1", "是", "有"}:
            return True
        if text in {"false", "no", "n", "0", "否", "无"}:
            return False
    return None


def _as_percent(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return max(0, min(100, round(value)))
    if isinstance(value, str):
        digits = "".join(ch for ch in value if ch.isdigit())
        if digits:
            return max(0, min(100, int(digits)))
    return None


def _as_confidence(value: Any) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number > 1:
        number = number / 100 if number <= 100 else 1.0
    return max(0.0, min(1.0, number))


def _normalize_analysis(
    payload: dict[str, Any],
    *,
    evidence: list[dict[str, Any]],
    cache_key: str,
    model: str,
) -> dict[str, Any]:
    """把模型 JSON 归一化成固定 feature 契约，缺失项不猜，保留 None/空值。"""
    raw_va = payload.get("visual_analysis")
    if not isinstance(raw_va, dict):
        raw_va = payload.get("features") if isinstance(payload.get("features"), dict) else payload
    va: dict[str, Any] = dict(raw_va or {})

    def first(*keys: str) -> Any:
        for key in keys:
            if key in va and va[key] is not None:
                return va[key]
        return None

    def first_flag(*keys: str) -> bool | None:
        return _as_bool(first(*keys))

    features: dict[str, Any] = {
        "pattern": _as_text(first("pattern", "print_pattern")),
        "lace": first_flag("lace", "lace_pattern"),
        "transparent": first_flag("transparent", "sheer", "see_through"),
        "exposed_skin": first_flag("exposed_skin", "exposed", "revealing_skin", "visible_skin"),
        "logo": first_flag("logo", "has_logo", "brand_logo"),
        "brand_logo_text": _as_text(first("brand_logo_text", "logo_text")),
        "watermark": first_flag("watermark", "has_watermark", "text_watermark"),
        "watermark_text": _as_text(first("watermark_text")),
        "certification_marks": first_flag(
            "certification_marks", "certifications", "certification_logo"
        ),
        "certification_text": _as_text(first("certification_text", "certifications_text")),
        "text_overlay": first_flag("text_overlay"),
        "blur": first_flag("blur"),
        "pixelation": first_flag("pixelation"),
        "obstruction_by_sticker_or_watermark": first_flag(
            "obstruction_by_sticker_or_watermark",
            "obstruction",
            "watermark_obstruction",
        ),
        "product_obscured": first_flag("product_obscured"),
        "accessories_not_included": first_flag("accessories_not_included"),
        "items_not_delivered": first_flag("items_not_delivered"),
        "misleading_before_after_comparison": first_flag(
            "misleading_before_after_comparison", "before_after_comparison"
        ),
        "misleading_effect_exaggeration": first_flag(
            "misleading_effect_exaggeration", "effect_exaggeration"
        ),
        "untrue_omission": first_flag("untrue_omission"),
        "authentic_product_reflection": first_flag(
            "authentic_product_reflection", "authentic_reflection"
        ),
        "consistent_with_listing": first_flag(
            "consistent_with_listing", "consistent", "matches_listing"
        ),
        "background": _as_text(first("background", "background_type")).lower() or None,
        "product_coverage_percent": _as_percent(
            first("product_coverage_percent", "coverage_percent", "product_coverage")
        ),
        "front_view_in_entirety": first_flag(
            "front_view_in_entirety", "front_view", "shows_front_in_entirety"
        ),
        "not_cropped": first_flag("not_cropped", "uncropped", "product_not_cropped"),
        "color_image": first_flag("color_image", "is_color"),
        "high_quality": first_flag("high_quality", "clear_quality"),
        "different_angles": first_flag("different_angles", "angles_differ"),
        "no_duplicate_same_angle": first_flag("no_duplicate_same_angle"),
        "origin_text": _as_text(first("origin_text", "origin", "country_of_origin")),
        "composition_text": _as_text(
            first("composition_text", "ingredients", "ingredient_label", "composition")
        ),
        "size_text": _as_text(first("size_text", "size_label")),
        "care_text": _as_text(first("care_text", "care_label", "wash_label")),
    }
    # 模型经常用 watermark=true 表示“贴纸/水印挡住商品”，这里统一映射到规则字段；
    # 两者分开存在时取真值，避免规则漏报。
    if features["watermark"] is True and features["obstruction_by_sticker_or_watermark"] is None:
        features["obstruction_by_sticker_or_watermark"] = True

    ocr_text = _as_text(payload.get("ocr_text") or payload.get("ocr") or payload.get("visible_text"))
    confidence = _as_confidence(payload.get("confidence", payload.get("overall_confidence")))
    return {
        "source": "ai",
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "confidence": confidence,
        # 阈值判断在平台规则里复用；这里也显式存 usable，前端可直接显示风险。
        "usable": confidence >= AUTO_EVIDENCE_MIN_CONFIDENCE,
        "analyzed_at": datetime.now(UTC).isoformat(),
        "evidence": evidence,
        "cache_key": cache_key,
        "ocr_text": ocr_text,
        "summary": _as_text(payload.get("summary")),
        **features,
    }


def _call_qwen(
    image_urls: list[str], product: Product | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """调用 Qwen-VL；不重试（失败交给上层 502/识别降级），避免重复扣费。"""
    settings = get_settings()
    if not settings.dashscope_api_key.strip():
        raise AutoEvidenceError("DASHSCOPE_API_KEY 未配置，跳过自动 OCR/视觉分析")
    data_urls = [_image_to_data_url(url) for url in image_urls]
    url = settings.qwen_vl_base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.dashscope_api_key}",
        "Content-Type": "application/json",
    }
    content_parts: list[dict[str, Any]] = [
        {"type": "image_url", "image_url": {"url": data_url}} for data_url in data_urls
    ]
    content_parts.append({"type": "text", "text": _build_prompt(product)})
    body: dict[str, Any] = {
        "model": settings.qwen_vl_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": content_parts},
        ],
        "temperature": 0.1,
    }
    if settings.qwen_vl_model.lower().startswith("qwen3"):
        body["enable_thinking"] = False
    try:
        response = httpx.post(
            url,
            headers=headers,
            json=body,
            timeout=settings.vision_timeout_seconds,
        )
        response.raise_for_status()
        payload = response.json()
        content = _extract_message_content(payload)
        parsed = _parse_json(content)
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        return parsed, usage
    except AutoEvidenceError:
        raise
    except (RecognitionError, httpx.HTTPError, ValueError) as exc:
        raise AutoEvidenceError(f"自动 OCR/视觉分析失败：{exc}") from exc
    except Exception as exc:
        raise AutoEvidenceError(f"自动 OCR/视觉分析失败：{exc}") from exc


def _response(
    product: Product,
    analysis: dict[str, Any],
    *,
    cached: bool,
) -> dict[str, Any]:
    """组装接口响应；若用户手工改过 ocr_text，返回手工值并标 manual_overridden。"""
    auto_ocr = _as_text(analysis.get("ocr_text"))
    current_ocr = _as_text(getattr(product, "ocr_text", None))
    manual_overridden = bool(current_ocr and current_ocr != auto_ocr)
    effective_ocr = current_ocr if manual_overridden else auto_ocr
    confidence = _as_confidence(analysis.get("confidence"))
    return {
        "product_id": product.id,
        "ocr_text": effective_ocr,
        "auto_ocr_text": auto_ocr,
        "visual_analysis": analysis,
        "confidence": confidence,
        "source": "ai",
        "model": analysis.get("model") or get_settings().qwen_vl_model,
        "analyzed_at": analysis.get("analyzed_at"),
        "evidence": analysis.get("evidence") or [],
        "cached": cached,
        "usable": confidence >= AUTO_EVIDENCE_MIN_CONFIDENCE,
        "manual_overridden": manual_overridden,
    }


def auto_analyze_product(
    db: Session,
    product: Product,
    detail_image_urls: list[str] | None = None,
) -> dict[str, Any]:
    """对商品主图/细节图跑自动 OCR+视觉分析并写回 Product。

    参数:
        db: 当前请求 Session；成功时 commit。
        product: 目标 Product。
        detail_image_urls: 可选细节图；不传则自动取手工上传图（最多 2 张）。
    返回:
        响应 dict（含 ocr_text/visual_analysis/confidence/source/analyzed_at/
        evidence/cached）；缓存命中不再次调用模型、不重复写库。
    异常:
        AutoEvidenceError：无图、无 Key、图片不可读、模型/解析失败；调用方转
        502（识别后台任务则吞掉并记录日志）。
    """
    selected = _select_images(db, product, detail_image_urls)
    evidence = _image_evidence(selected)
    key = _cache_key(evidence)
    existing = getattr(product, "visual_analysis", None)
    if (
        isinstance(existing, dict)
        and existing.get("source") == "ai"
        and existing.get("cache_key") == key
    ):
        return _response(product, existing, cached=True)

    payload, _usage = _call_qwen([url for url, _role in selected], product)
    analysis = _normalize_analysis(
        payload,
        evidence=evidence,
        cache_key=key,
        model=get_settings().qwen_vl_model,
    )
    # 保留手工 ocr_text：只有当当前值为空、或等于上一份自动 OCR 时才覆盖；
    # 用户一旦手工改过，自动分析只更新 visual_analysis，不动手工文本。
    previous_auto = (
        _as_text(existing.get("ocr_text"))
        if isinstance(existing, dict) and existing.get("source") == "ai"
        else ""
    )
    current_ocr = _as_text(getattr(product, "ocr_text", None))
    manual = bool(current_ocr and current_ocr != previous_auto)
    product.visual_analysis = analysis
    if not manual:
        product.ocr_text = analysis["ocr_text"]
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(product)
    return _response(product, analysis, cached=False)


def run_auto_evidence_for_product(product_id: str) -> None:
    """识别后的 best-effort 后台任务：失败只记日志，不阻塞识别、不伪造结果。"""
    try:
        with SessionLocal() as db:
            product = db.get(Product, product_id)
            if product is None:
                return
            try:
                auto_analyze_product(db, product)
            except AutoEvidenceError as exc:
                logger.info("auto evidence skipped for product %s: %s", product_id, exc)
            except Exception:
                db.rollback()
                logger.exception("auto evidence failed for product %s", product_id)
    except Exception:
        logger.exception("auto evidence background task failed for product %s", product_id)
