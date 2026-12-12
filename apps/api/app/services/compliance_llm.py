"""LLM-assisted compliance review.

Deterministic checks in ``compliance.py`` are the fallback and the hard guard.
The LLM handles paraphrases, translations and context that keyword rules miss.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

from app.config import get_settings
from app.models import Generation
from app.services.compliance import (
    PENALTY,
    SIZE_MEASURE,
    _text,
    check_listing,
)
from app.services.llm import _message_content, _parse_json, _post

logger = logging.getLogger(__name__)

RULES_VERSION = "0.3.1-llm"

RULE_SPECS: list[dict[str, str]] = [
    {
        "rule_id": "COMPOSITION",
        "category": "成分与洗护",
        "location": "fabric/care",
        "what": "是否说明纤维名称/比例和洗护方式；同义表达、百分比写法都算。",
    },
    {
        "rule_id": "SIZE_CHART",
        "category": "尺码换算",
        "location": "size_chart",
        "what": "默认单位是 cm，不要求写 cm；有尺码表并说明下胸围/上胸围测量方法即通过，不强制要求亚洲码换算。",
    },
    {
        "rule_id": "ORIGIN",
        "category": "原产地/认证",
        "location": "description",
        "what": "是否说明原产地/制造地/进口商；任何语言、任何合理表述都算。",
    },
    {
        "rule_id": "IMAGE",
        "category": "图片合规",
        "location": "image",
        "what": "文案是否描述过度暴露、绝对化图片文案或水印；图片本身无法审核，默认 pass 并提示人工复核。",
    },
    {
        "rule_id": "CLAIM_EFFICACY",
        "category": "功效宣称",
        "location": "title/keywords",
        "what": "是否承诺医疗、抗菌、丰胸、减肥、矫正、永久等功效；普通支撑/聚拢/舒适描述不算功效承诺。",
    },
    {
        "rule_id": "ABSOLUTE",
        "category": "绝对化用语",
        "location": "title/description",
        "what": "是否使用 Best Seller、No.1、Top 1、100%、顶级、最 等无法证明的绝对化表述；成分百分比不算。",
    },
    {
        "rule_id": "PROMO",
        "category": "促销规则",
        "location": "title/description",
        "what": "稳健版不应出现限时/折扣/秒杀；促销版可以出现，但必须真实、可证明。",
    },
    {
        "rule_id": "IP",
        "category": "知识产权",
        "location": "image/copy",
        "what": "是否出现品牌 logo、明星肖像、他人专利结构或明显侵权描述；文本没有则 pass。",
    },
]

_MEDICAL = re.compile(r"治疗|治愈|抗菌|杀菌|丰胸|减肥|矫正|医用|医疗级", re.IGNORECASE)
_ABSOLUTE = re.compile(r"best\s*seller|no\.?\s*1|top\s*1|第一品牌|绝对|永久|顶级", re.IGNORECASE)


def _prompt(generation: Generation) -> str:
    content = json.dumps(generation.content or {}, ensure_ascii=False, indent=2)
    rules = "\n".join(
        f"- {item['rule_id']}（{item['category']}）：{item['what']}"
        for item in RULE_SPECS
    )
    return f"""你是普宁内衣产业带的跨境商品合规审核员。请审核下面这套商品文案。

【文案语言】{generation.language}
【平台】{generation.platform}
【版本】{generation.variant}（stable=稳健版，social=种草版，promo=促销版）
【文案 JSON】
{content}

【审核规则】
{rules}

【判定标准】
- pass：语义上满足要求，或没有该风险；允许同义表达、翻译表达、不同句式。
- warn：可能有问题，但需要人工确认；不确定时用 warn，不要直接判 pass。
- high：明确违反，必须修改才能上架。
- 不要因为“没有出现某个关键词”就判 warn；先理解句子的意思。
- 不要编造文案里没有的信息。
- 成分：必须同时出现纤维名称和百分比。只有 Nylon/Spandex、棉/氨纶等名称、没有任何百分比时判 warn；只有 stretch fabric、bahan stretch、其他 等笼统描述时判 high；洗护完整不能抵消成分缺失。
- 原产地：跨境平台 listing 未写原产地/制造地/进口商时判 high；写了但只到城市/工厂、没有国家时判 warn。
- 尺码：默认单位是 cm，不要因为没写“cm”判 warn。有尺码表且说明下胸围/上胸围测量方法即 pass；只有数字、没有测量方法且没有亚洲码/目标市场换算时才 warn。
- 功效：{generation.platform} 为 id 时，push-up、lift、聚拢、托高按 KN-COMP-002 判 warn，建议改为 supportive fit；非 id 平台普通 push-up/support 描述可以 pass。
- IMAGE 只审文案层面的图片描述；图片本身交给人工复核，默认 pass。
- message 与 suggestion 各不超过 80 个汉字，避免长解释。
- 只输出 JSON，不要 markdown，不要解释。

【输出格式】
{{
  "checks": [
    {{
      "rule_id": "COMPOSITION",
      "level": "pass|warn|high",
      "message": "一句话说明判定依据",
      "suggestion": "可执行的修改建议（pass 时写保持/复核建议）"
    }}
  ]
}}
必须且只能输出上面 8 个 rule_id，每个一次。"""


def _request_llm(prompt: str) -> dict[str, Any]:
    settings = get_settings()
    if not settings.deepseek_api_key:
        raise RuntimeError("DEEPSEEK_API_KEY 未配置")
    body = {
        "model": settings.deepseek_model,
        "messages": [
            {
                "role": "system",
                "content": "你是严格的跨境商品合规审核员，只输出 JSON。",
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": 3000,
        "response_format": {"type": "json_object"},
    }
    last_error: Exception | None = None
    for _ in range(2):
        try:
            payload = _post(body, settings)
            return _parse_json(_message_content(payload))
        except Exception as exc:  # noqa: BLE001 - retry any provider error
            last_error = exc
    raise last_error or RuntimeError("LLM compliance review returned no content")


def _call_llm(generation: Generation) -> dict[str, Any]:
    return _request_llm(_prompt(generation))


def _fallback_check(generation: Generation, rule_id: str) -> dict[str, Any]:
    result = check_listing(generation)
    for item in result["checks"]:
        if item["rule_id"] == rule_id:
            return item
    raise KeyError(rule_id)


def _normalize(generation: Generation, raw: dict[str, Any]) -> dict[str, Any]:
    by_id: dict[str, dict[str, Any]] = {}
    for item in raw.get("checks", []):
        if isinstance(item, dict) and item.get("rule_id") in {s["rule_id"] for s in RULE_SPECS}:
            by_id[item["rule_id"]] = item

    checks: list[dict[str, Any]] = []
    for spec in RULE_SPECS:
        item = by_id.get(spec["rule_id"])
        if not item:
            item = _fallback_check(generation, spec["rule_id"])
        level = item.get("level")
        if level not in {"pass", "warn", "high"}:
            item = _fallback_check(generation, spec["rule_id"])
            level = item["level"]
        checks.append(
            {
                "rule_id": spec["rule_id"],
                "category": spec["category"],
                "level": level,
                "message": str(item.get("message") or "")[:300],
                "suggestion": str(item.get("suggestion") or "")[:300],
                "location": spec["location"],
            }
        )

    return _finish(generation, checks)


def _finish(generation: Generation, checks: list[dict[str, Any]]) -> dict[str, Any]:
    text = _text(generation.content or {})
    by_id = {item["rule_id"]: item for item in checks}
    if _MEDICAL.search(text) and by_id["CLAIM_EFFICACY"]["level"] == "pass":
        by_id["CLAIM_EFFICACY"].update(
            level="high",
            message="检测到医疗/功效类表述，需删除或改为非医疗描述。",
            suggestion="删除治疗、抗菌、丰胸、减肥、矫正、医用等表述。",
        )
    if _ABSOLUTE.search(text) and by_id["ABSOLUTE"]["level"] == "pass":
        by_id["ABSOLUTE"].update(
            level="high",
            message="检测到无法证明的绝对化表述。",
            suggestion="改为可证明的 Top-rated、long-lasting 等表述。",
        )

    size = by_id.get("SIZE_CHART")
    rows = (generation.content or {}).get("size_chart") or []
    chart_text = " ".join(
        str(value)
        for row in rows
        if isinstance(row, dict)
        for value in row.values()
    )
    if (
        size
        and size["level"] == "warn"
        and rows
        and SIZE_MEASURE.search(f"{text} {chart_text}")
    ):
        size.update(
            level="pass",
            message="尺码表默认使用 cm，并说明了测量方法。",
            suggestion="保持尺码表与测量说明一致。",
        )

    counts = {"pass": 0, "warn": 0, "high": 0}
    for item in checks:
        counts[item["level"]] += 1
    score = max(0, 100 - counts["warn"] * PENALTY["warn"] - counts["high"] * PENALTY["high"])
    return {
        "generation_id": generation.id,
        "score": score,
        "export_allowed": counts["warn"] == 0 and counts["high"] == 0,
        "counts": counts,
        "checks": checks,
        "rules_version": RULES_VERSION,
        "checked_at": datetime.now(UTC),
    }


def score_checks(generation: Generation, checks: list[dict[str, Any]]) -> dict[str, Any]:
    """Recompute score from already-judged checks without another LLM call."""
    return _finish(generation, checks)


def _single_prompt(generation: Generation, spec: dict[str, str]) -> str:
    content = json.dumps(generation.content or {}, ensure_ascii=False, indent=2)
    return f"""你是普宁内衣产业带的跨境商品合规审核员。只审核下面这一条规则，不要审核其他规则。

【文案语言】{generation.language}
【平台】{generation.platform}
【版本】{generation.variant}
【文案 JSON】
{content}

【规则】{spec['rule_id']}（{spec['category']}）：{spec['what']}
【判定】
- pass：语义上满足要求，或没有该风险；允许同义表达、翻译表达、不同句式。
- warn：可能有问题，需要人工确认；不确定时用 warn，不要直接判 pass。
- high：明确违反，必须修改才能上架。
- 不要因为“没有出现某个关键词”就判 warn；先理解句子的意思。
- 不要编造文案里没有的信息。
- IMAGE 只审文案层面的图片描述；图片本身默认人工复核，没有描述风险时判 pass。
- message 与 suggestion 各不超过 80 个汉字。
- 只输出 JSON，不要 markdown，不要解释。

【输出格式】
{{"rule_id":"{spec['rule_id']}","level":"pass|warn|high","message":"一句话依据","suggestion":"可执行建议"}}"""


def _normalize_single(generation: Generation, spec: dict[str, str], raw: dict[str, Any]) -> dict[str, Any]:
    level = raw.get("level")
    if level not in {"pass", "warn", "high"}:
        return _fallback_check(generation, spec["rule_id"])
    check = {
        "rule_id": spec["rule_id"],
        "category": spec["category"],
        "level": level,
        "message": str(raw.get("message") or "")[:300],
        "suggestion": str(raw.get("suggestion") or "")[:300],
        "location": spec["location"],
    }
    if check["rule_id"] == "CLAIM_EFFICACY" and _MEDICAL.search(_text(generation.content or {})):
        check.update(level="high", message="检测到医疗/功效类表述，需删除或改为非医疗描述。", suggestion="删除治疗、抗菌、丰胸、减肥、矫正、医用等表述。")
    if check["rule_id"] == "ABSOLUTE" and _ABSOLUTE.search(_text(generation.content or {})):
        check.update(level="high", message="检测到无法证明的绝对化表述。", suggestion="改为可证明的 Top-rated、long-lasting 等表述。")
    return check


def assess_single(generation: Generation, rule_id: str) -> dict[str, Any]:
    """Review only one rule, so fixing one field does not rerun all checks."""
    spec = next((item for item in RULE_SPECS if item["rule_id"] == rule_id), None)
    if spec is None:
        raise KeyError(rule_id)
    if rule_id == "IMAGE":
        return _fallback_check(generation, rule_id)
    try:
        return _normalize_single(generation, spec, _request_llm(_single_prompt(generation, spec)))
    except Exception:
        logger.exception("LLM single-rule review failed; falling back to rules")
        return _fallback_check(generation, rule_id)


def assess_compliance(generation: Generation) -> dict[str, Any]:
    """Semantic review first, deterministic rules as fallback."""
    try:
        return _normalize(generation, _call_llm(generation))
    except Exception:
        logger.exception("LLM compliance review failed; falling back to rules")
        result = check_listing(generation)
        result["rules_version"] = f"{result['rules_version']}-fallback"
        return result
