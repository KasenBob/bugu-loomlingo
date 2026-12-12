"""OpenAI-compatible LLM copywriting client.

The default provider is DeepSeek's official API; any OpenAI-compatible
endpoint (including DashScope's DeepSeek models) can be used by changing
DEEPSEEK_BASE_URL / DEEPSEEK_MODEL.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx

from app.config import get_settings
from app.models import Generation, Product

logger = logging.getLogger(__name__)

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)
_CJK = re.compile(r"[\u4e00-\u9fff]")

PLATFORM_LIMITS = {
    "tiktok": {"title": 80, "bullets": 5, "keywords": 6},
    "shopee": {"title": 120, "bullets": 5, "keywords": 6},
    "lazada": {"title": 150, "bullets": 6, "keywords": 8},
}
LANGUAGE_NAMES = {
    "en": "English",
    "id": "Bahasa Indonesia",
    "th": "ภาษาไทย",
    "zh": "中文",
}
VARIANT_GUIDE = {
    "stable": "稳健版：专业克制，先功能后证据，不制造紧迫感，不写折扣。",
    "social": "种草版：第一人称、场景化、像真实用户分享，但不夸张、不做功效承诺。",
    "promo": "促销版：可以有紧迫感和折扣信息，但必须真实、可证明，不能写绝对化用语。",
}


class CopyGenerationError(RuntimeError):
    """Raised when the LLM call or its JSON output cannot be used."""


def _facts(product: Product) -> dict[str, Any]:
    attributes = product.attributes or {}
    items = attributes.get("items", {}) if isinstance(attributes, dict) else {}

    def value(key: str, default: str = "") -> Any:
        item = items.get(key)
        if isinstance(item, dict):
            return item.get("value", default)
        return default

    return {
        "sku": product.sku,
        "title": product.title,
        "category": value("category"),
        "cup": value("cup"),
        "strap": value("strap"),
        "lace": value("lace"),
        "fabric": value("fabric"),
        "craft": value("craft"),
        "style": value("style"),
        "selling_points": value("selling_points", []),
        "size_chart": attributes.get("size_chart", [])
        if isinstance(attributes, dict)
        else [],
    }


def _prompt(
    product: Product,
    platform: str,
    language: str,
    variant: str,
    sources: list[dict[str, Any]],
    limits: dict[str, int],
) -> str:
    facts = json.dumps(_facts(product), ensure_ascii=False, indent=2)
    source_lines = (
        "\n".join(
            f"- {item.get('code', '')} {item.get('title', '')}：{item.get('note', '')}"
            for item in sources[:4]
        )
        or "- 无"
    )
    return f"""你是普宁内衣产业带的出海文案编辑。请根据商品事实和知识库，写一套 {LANGUAGE_NAMES.get(language, "English")} 商品文案。

【商品事实】
{facts}

【知识库依据】
{source_lines}

【平台与版本】
- 平台：{platform}
- 语言：{LANGUAGE_NAMES.get(language, "English")}
- 版本：{VARIANT_GUIDE.get(variant, VARIANT_GUIDE["stable"])}
- 标题不超过 {limits["title"]} 个字符；5 条卖点；6 个关键词。

【硬性规则】
1. 只能使用商品事实和知识库里出现的信息；不得编造成分比例、认证、销量、排名、专利或医疗效果。
2. 不得写医疗/功效承诺：治疗、抗菌、丰胸、减肥、矫正、永久、100% 有效等。
3. 不得写绝对化用语：Best Seller、No.1、Top 1、100%、顶级、最。
4. 稳健版不得写 Last chance、30% off、限时、秒杀；促销版可以写，但必须真实可证明。
5. 英文/印尼语/泰语文案里不得出现中文；中文原版必须用中文。
6. 只输出 JSON，不要 markdown，不要解释。

【输出格式】
{{
  "title": "标题",
  "bullets": ["卖点1", "卖点2", "卖点3", "卖点4", "卖点5"],
  "description": "60-90 词描述",
  "keywords": ["kw1", "kw2", "kw3", "kw4", "kw5", "kw6"]
}}"""


def _parse_json(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text.removeprefix("json").strip()
    match = _JSON_BLOCK.search(text)
    if not match:
        raise CopyGenerationError("模型输出里找不到 JSON")
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise CopyGenerationError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(payload, dict):
        raise CopyGenerationError("模型输出不是 JSON 对象")
    return payload


def _normalize(
    payload: dict[str, Any], language: str, limits: dict[str, int]
) -> dict[str, Any]:
    title = payload.get("title")
    bullets = payload.get("bullets")
    description = payload.get("description")
    keywords = payload.get("keywords")

    if not isinstance(title, str) or not title.strip():
        raise CopyGenerationError("缺少 title")
    if not isinstance(bullets, list) or len(bullets) < 3:
        raise CopyGenerationError("bullets 少于 3 条")
    if not isinstance(description, str) or len(description.strip()) < 20:
        raise CopyGenerationError("description 太短")
    if not isinstance(keywords, list) or len(keywords) < 3:
        raise CopyGenerationError("keywords 少于 3 个")

    title = title.strip()
    if len(title) > limits["title"]:
        title = title[: limits["title"]].rstrip(" -—,，")
    bullets = [str(item).strip() for item in bullets if str(item).strip()][
        : limits["bullets"]
    ]
    keywords = [str(item).strip().lower() for item in keywords if str(item).strip()]
    keywords = list(dict.fromkeys(keywords))[: limits["keywords"]]
    if len(bullets) < 3 or len(keywords) < 3:
        raise CopyGenerationError("可用卖点或关键词不足")

    combined = "\n".join([title, description, *bullets, *keywords])
    if language in {"en", "id"} and _CJK.search(combined):
        raise CopyGenerationError("英文/印尼语文案里出现中文")

    return {
        "title": title,
        "bullets": bullets,
        "description": description.strip(),
        "keywords": keywords,
    }


def _post(body: dict[str, Any], settings: Any) -> dict[str, Any]:
    url = settings.deepseek_base_url.rstrip("/") + "/chat/completions"
    response = httpx.post(
        url,
        headers={
            "Authorization": f"Bearer {settings.deepseek_api_key}",
            "Content-Type": "application/json",
        },
        json=body,
        timeout=settings.content_timeout_seconds,
    )
    if response.status_code == 400 and "response_format" in body:
        body = {k: v for k, v in body.items() if k != "response_format"}
        response = httpx.post(
            url,
            headers={
                "Authorization": f"Bearer {settings.deepseek_api_key}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=settings.content_timeout_seconds,
        )
    response.raise_for_status()
    return response.json()


def _message_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices:
        raise CopyGenerationError("模型没有返回 choices")
    content = choices[0].get("message", {}).get("content", "")
    if not isinstance(content, str) or not content.strip():
        raise CopyGenerationError("模型返回内容为空")
    return content


def _cost(usage: dict[str, Any], settings: Any) -> float:
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    return round(
        prompt / 1_000_000 * settings.deepseek_input_price_cny_per_million
        + completion / 1_000_000 * settings.deepseek_output_price_cny_per_million,
        4,
    )


def generate_copy(
    product: Product,
    platform: str,
    language: str,
    variant: str,
    sources: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    if not settings.deepseek_api_key.strip():
        raise CopyGenerationError("DEEPSEEK_API_KEY 未配置")

    limits = PLATFORM_LIMITS.get(platform, PLATFORM_LIMITS["tiktok"])
    body: dict[str, Any] = {
        "model": settings.deepseek_model,
        "messages": [
            {"role": "system", "content": "你是严谨的出海商品文案编辑，只输出 JSON。"},
            {
                "role": "user",
                "content": _prompt(
                    product, platform, language, variant, sources or [], limits
                ),
            },
        ],
        "temperature": 0.6,
        "response_format": {"type": "json_object"},
    }

    started = time.perf_counter()
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            payload = _post(body, settings)
            copy = _normalize(_parse_json(_message_content(payload)), language, limits)
            usage = payload.get("usage") or {}
            return {
                **copy,
                "model": settings.deepseek_model,
                "usage": usage,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "cost_cny": _cost(usage, settings),
                "cost_note": "按 token 估算，实际以账单为准",
            }
        except Exception as exc:  # noqa: BLE001 - retry once, caller falls back
            last_error = exc
            logger.warning("DeepSeek copy attempt %s failed: %s", attempt + 1, exc)
            if attempt == 0:
                body["messages"][1]["content"] += (
                    "\n\n上一次输出不可用：只输出合法 JSON，字段齐全，不要解释。"
                )

    raise CopyGenerationError(f"DeepSeek 文案生成失败：{last_error}") from last_error


def translate_text(text: str, target_language: str) -> tuple[str, str]:
    """Translate user-entered correction text into the listing language.

    Chinese corrections are the common case: the operator writes a fix in
    Chinese, and the listing/image pipeline needs the target language. If the
    text is already target-language or the target is Chinese, return it as-is
    so we do not pay for a no-op translation.
    """
    settings = get_settings()
    source = text.strip()
    if not source:
        return "", "local"
    if target_language == "zh":
        if _CJK.search(source):
            return source, "local"
    elif not _CJK.search(source):
        return source, "local"

    language = "中文" if target_language == "zh" else LANGUAGE_NAMES.get(
        target_language, "English"
    )
    body: dict[str, Any] = {
        "model": settings.deepseek_model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是电商合规文案翻译。只做翻译，不扩写、不添加功效承诺。"
                    "保留数字、百分比、纤维名称、尺码和换行；只输出译文。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"把下面的文本翻译成{language}。只输出译文，不要解释：\n\n{source}"
                ),
            },
        ],
        "temperature": 0.0,
        "max_tokens": 800,
    }
    translated = ""
    last_error = ""
    for attempt in range(2):
        try:
            body["max_tokens"] = 1200
            payload = _post(body, settings)
            translated = _message_content(payload).strip()
            if translated:
                break
            last_error = "模型返回内容为空"
        except Exception as exc:
            if isinstance(exc, (httpx.TransportError, OSError)):
                last_error = "翻译服务网络不可用，请稍后重试"
            else:
                last_error = str(exc)
            translated = ""
        if attempt == 0:
            logger.warning("translation empty/error, retrying: %s", last_error)
            time.sleep(0.6)

    if not translated:
        raise CopyGenerationError(f"翻译失败：{last_error or '模型返回内容为空'}")
    if target_language in {"en", "id"} and _CJK.search(translated):
        raise CopyGenerationError("翻译结果仍含中文，请调整原文后重试")
    return translated, settings.deepseek_model


def suggest_compliance_fix(
    product: Product,
    generation: Generation,
    rule_id: str,
    category: str,
    message: str,
    suggestion: str,
) -> dict[str, str]:
    """Ask the copy model for a Chinese fix draft based on known product facts.

    The draft is intentionally Chinese: the operator reviews it, then the
    existing save path translates it into the listing language.
    """
    settings = get_settings()
    facts = _facts(product)
    content = generation.content or {}
    fallback_text = {
        "SIZE_CHART": "亚洲尺码，购买前请测量下胸围和上胸围，并按尺码表选择。",
        "ORIGIN": "中国广东普宁制造。",
        "CLAIM_EFFICACY": "舒适承托，日常穿着不勒不闷。",
        "ABSOLUTE": "普宁工厂直供，品质稳定。",
        "PROMO": "常规款，长期在售。",
    }.get(rule_id, suggestion or "请按合规建议补充说明。")
    fallback = {
        "text": fallback_text,
        "fabric": str(content.get("fabric") or facts.get("fabric") or ""),
        "care": str(content.get("care") or "冷水手洗，不可漂白，阴凉处晾干。"),
        "model": "fallback",
        "mock": True,
    }
    if not settings.deepseek_api_key.strip():
        return fallback

    is_composition = rule_id == "COMPOSITION"
    output_spec = (
        '{"fabric":"中文成分与百分比，一句话","care":"中文洗护说明，一句话"}'
        if is_composition
        else '{"text":"只针对这一条规则的中文修正文案，20-80字"}'
    )
    rule_scope = {
        "ORIGIN": "只写原产地/制造商，例如“中国广东普宁制造。”；禁止提成分、尺码、功效、图片或其他规则。",
        "SIZE_CHART": "只写尺码测量方法或亚洲码换算；禁止提原产地、成分、功效或其他规则。",
        "COMPOSITION": "只写纤维名称、百分比和洗护；禁止提原产地、尺码、功效或其他规则。",
        "CLAIM_EFFICACY": "只改写功效表述为舒适/支撑等非医疗说法；禁止提原产地、成分、尺码或其他规则。",
        "ABSOLUTE": "只改写绝对化用语；禁止提原产地、成分、尺码或其他规则。",
        "PROMO": "只改写促销/限时表述；禁止提原产地、成分、尺码或其他规则。",
        "IMAGE": "只写图片合规说明；禁止提原产地、成分、尺码或其他规则。",
        "IP": "只写知识产权合规说明；禁止提原产地、成分、尺码或其他规则。",
    }.get(rule_id, "只修改当前规则对应的内容，禁止提及其他规则。")
    prompt = f"""你是普宁内衣出海平台的合规文案助手。只输出 JSON，不要解释、不要分析、不要列清单。

【商品已知信息】
{json.dumps(facts, ensure_ascii=False)}

【当前 listing 文案（仅供核对事实，禁止复述）】
{json.dumps(content, ensure_ascii=False)}

【需要修正的规则】
{rule_id}（{category}）：{message}
审核建议：{suggestion}

【硬性要求】
- 只输出这一条规则的修正内容，最多 2 句、80 个汉字。
- {rule_scope}
- 不要输出“当前 listing 写了什么”“建议同时修改其他项”这类分析。
- 不编造商品没有的信息；没有可靠数据时只写“请按洗标/备案资料补充”。
- 成分必须给数字百分比；没有可靠数据不要猜。
- 尺码默认单位是 cm。
- 输出格式：{output_spec}
"""
    body = {
        "model": settings.deepseek_model,
        "messages": [
            {"role": "system", "content": "你是严谨的电商合规文案编辑，只输出当前规则的一条中文修正，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": 240,
        "response_format": {"type": "json_object"},
    }
    try:
        payload = _post(body, settings)
        raw = _parse_json(_message_content(payload))
        result = {
            "text": str(raw.get("text") or "").strip(),
            "fabric": str(raw.get("fabric") or "").strip(),
            "care": str(raw.get("care") or "").strip(),
            "model": settings.deepseek_model,
            "mock": False,
        }
        if is_composition:
            if result["fabric"]:
                fallback["fabric"] = result["fabric"]
            if result["care"]:
                fallback["care"] = result["care"]
            fallback.update(model=result["model"], mock=False)
            return fallback
        if result["text"]:
            text = result["text"].strip()
            if len(text) <= 120:
                return {**result, "text": text}
            logger.warning("Compliance fix suggestion too long (%s chars); using fallback", len(text))
            return fallback
    except Exception as exc:  # noqa: BLE001 - fallback keeps the UI usable
        logger.warning("Compliance fix suggestion failed: %s", exc)
    return fallback
