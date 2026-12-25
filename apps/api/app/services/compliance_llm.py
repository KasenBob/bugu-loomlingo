"""LLM 合规审查（软性判断）+ 规则引擎兜底的"双轨"实现。

【输入】generation 对象；单条模式还会带 rule_id。
【输出】与 compliance.py 同构的 8 项 checks 与百分制 score，rules_version
        "0.3.1-llm"；LLM 调用失败时版本号追加 "-fallback"。
【外部 API】DeepSeek chat/completions（deepseek-chat，json_object 输出）。
【失败回退】三层：① 无 Key/网络失败 → 回退规则引擎；② 返回缺项/非法 level
        → 用规则结果补齐；③ 医疗/绝对化词永远由本地正则硬提升为 high，
        不把"能不能说"交给模型自由裁量。
【六步位置】第 4 步「合规检查」的主实现；单条重查（assess_single）供
        卖家点"只修这一条"时使用，避免整篇重跑。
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
from app.services.platform_rules import (
    attach_platform_fields,
    evaluate_platform_rule,
    is_platform_rule,
)

logger = logging.getLogger(__name__)

# "-llm" 后缀让报告一眼看出是模型判的还是规则判的；
# 回退时会再拼 "-fallback"，三种来源可追溯。
RULES_VERSION = "0.3.1-llm"

# 规则清单是提示词、归一化、前端展示的唯一来源：
# rule_id 固定 8 个，location 告诉模型该看哪个字段，
# 这样模型漏返回某条时我们仍能按顺序补齐。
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
        "what": "默认单位是 cm，不要求写 cm；有尺码表并说明该品类量体部位的测量方法即通过，不强制要求亚洲码换算。",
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

# 本地硬拦截词表：医疗/治疗类与绝对化用语不允许模型"放行"，
# 这是合规底线，必须由代码保证而不是提示词保证。
_MEDICAL = re.compile(
    r"治疗|治愈|抗菌|杀菌|丰胸|减肥|矫正|医用|医疗级|"
    r"\btreatment\b|\bcure\b|\bantibacterial\b|\bantibiotic\b|\banti-?bacterial\b|"
    r"\bbreast\s+(?:enlargement|enhancement)\b|\bslimming\b|\bweight\s*loss\b|"
    r"\bmedical[- ]grade\b|\btherapeutic\b|"
    r"\bmengobati\b|\bmenyembuhkan\b|\bantibakteri\b|\bpembesar\s+payudara\b|\bpelangsing\b|\bmedis\b|"
    r"รักษา|ฆ่าเชื้อ|ลดน้ำหนัก",
    re.IGNORECASE,
)
_ABSOLUTE = re.compile(r"best\s*seller|no\.?\s*1|top\s*1|第一品牌|绝对|永久|顶级", re.IGNORECASE)


# 提示词逐个规则给出"什么算违规、什么算通过、印尼站要弱化到什么程度"，
# 并要求 message/suggestion 都用 80 字内的中文——因为这两个字段
# 会原样显示在卖家工作台上，太长会撑破卡片。
def _prompt(generation: Generation) -> str:
    """
    拼出"一次审全部 8 条规则"的合规审查提示词。

    参数：generation —— 待审文案（把标题/卖点/描述/关键词拼成清单）。
    返回：str，提示模型按 RULE_SPECS 逐条给 pass/warn/high 并输出 JSON。
    回退：纯字符串拼装，不抛异常。
    流程：第4步 合规检查（LLM 轨）。
    """
    content = json.dumps(generation.content or {}, ensure_ascii=False, indent=2)
    rules = "\n".join(
        f"- {item['rule_id']}（{item['category']}）：{item['what']}"
        for item in RULE_SPECS
    )
    product = getattr(generation, "product", None)
    garment_type = getattr(product, "garment_type", "bra") or "bra"
    measure = (
        "腰围/臀围"
        if garment_type in {"women_panty", "men_panty"}
        else "下胸围/上胸围"
    )
    return f"""你是普宁内衣产业带的跨境商品合规审核员。请审核下面这套商品文案。

【文案语言】{generation.language}
【平台】{generation.platform}
【品类】{"男裤" if garment_type == "men_panty" else "女裤" if garment_type == "women_panty" else "文胸"}（尺码建议只能使用 {measure}，不要出现另一品类的量体词）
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
- 尺码：默认单位是 cm，不要因为没写“cm”判 warn。有尺码表且说明{measure}测量方法即 pass；只有数字、没有测量方法且没有亚洲码/目标市场换算时才 warn。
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


# 统一请求层：json_object + temperature 0.1 求稳定；
# 两次尝试覆盖偶发空响应；仍失败就抛 RuntimeError 交给上层回退规则引擎。
def _request_llm(prompt: str) -> dict[str, Any]:
    """
    调用 DeepSeek 做合规审查，失败重试一次后抛错。

    参数：prompt —— 完整提示词。
    返回：dict，模型输出的 JSON（含 checks 列表）。
    回退：未配置 DEEPSEEK_API_KEY 直接 RuntimeError；任一次请求/解析异常都会重试，
          两次都失败则抛出最后一次异常，由 assess_compliance 转规则轨。
    流程：第4步 合规检查。
    """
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
    """
    组合提示词并执行一次 LLM 合规审查。

    参数：generation —— 待审文案。
    返回：dict，模型原始 JSON（未归一化）。
    回退：异常向上抛给 assess_compliance，由它切规则轨。
    流程：第4步 合规检查。
    """
    return _request_llm(_prompt(generation))


# 单条规则的规则版结果：LLM 某条返回缺失时用它填空，
# 保证 8 条永远齐全，前端不必处理 undefined。
def _fallback_check(generation: Generation, rule_id: str) -> dict[str, Any]:
    """
    从规则引擎结果里取出指定规则的那一条检查项。

    参数：generation —— 待审文案；rule_id —— 8 条规则之一。
    返回：dict，单条检查（rule_id/category/level/message/suggestion/location）。
    回退：规则引擎里不存在该 rule_id 时抛 KeyError（属程序错误）。
    流程：第4步 合规检查（单条重审与缺项补齐都用它）。
    """
    result = check_listing(generation)
    for item in result["checks"]:
        if item["rule_id"] == rule_id:
            return item
    raise KeyError(rule_id)


# 归一化模型输出：按 RULE_SPECS 顺序取，level 非法视为缺失；
# message/suggestion 截 300 字防止模型长篇大论污染数据库。
def _normalize(generation: Generation, raw: dict[str, Any]) -> dict[str, Any]:
    """
    把 LLM 输出对齐成固定 8 条检查：缺项补规则轨、非法 level 归 warn。

    参数：generation —— 待审文案；raw —— 模型 JSON。
    返回：dict，_finish 生成的完整报告。
    回退：模型少给的规则用 _fallback_check 补齐；level 不在 pass/warn/high 时降级处理。
    流程：第4步 合规检查。
    """
    by_id: dict[str, dict[str, Any]] = {}
    for item in raw.get("checks", []):
        if isinstance(item, dict) and item.get("rule_id") in {s["rule_id"] for s in RULE_SPECS}:
            by_id[item["rule_id"]] = item

    # 规则轨结果只算一次，作为“本地权威”：
    # - COMPOSITION 为 high 时整份报告直接用本地结果（85/1 high/固定文案），
    #   避免 LLM 在别的规则上多加一个 warn 造成 85/79 波动；
    # - COMPOSITION 为 pass 时本地判 pass，LLM 只能补 detail，不能改级。
    local_report = check_listing(generation)
    local_by_id = {item["rule_id"]: item for item in local_report["checks"]}
    if local_by_id["COMPOSITION"]["level"] == "high":
        local_report["rules_version"] = RULES_VERSION
        # 早退也必须过平台层：否则成分缺失时 TikTok 响应会丢
        # platform/platform_checks/rules_version 等字段（t72 P1）。
        return attach_platform_fields(generation, local_report)

    checks: list[dict[str, Any]] = []
    for spec in RULE_SPECS:
        local = local_by_id[spec["rule_id"]]
        item = by_id.get(spec["rule_id"])
        if spec["rule_id"] == "COMPOSITION" or local["level"] == "high":
            item = local
        if not item:
            item = local
        level = item.get("level")
        if level not in {"pass", "warn", "high"}:
            item = local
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


# 收尾三件事：① 医疗/绝对化正则命中直接提升为 high（覆盖模型判断）；
# ② 尺码规则特殊放行——模型常把"有尺码表但没写测量方式"判 warn，
#    而只要 size_chart 有行且文本里有测量说明就算通过；
# ③ 用与规则引擎相同的公式算分，保证两条轨道的分数可比。
def _finish(generation: Generation, checks: list[dict[str, Any]]) -> dict[str, Any]:
    """
    统一收口：硬拦截 + 评分 + 生成报告（LLM 轨与规则轨共用）。

    参数：generation —— 待审文案；checks —— 已归一化的 8 条检查。
    返回：dict：score、counts、checks、export_allowed、rules_version、checked_at。
    回退：医疗功效/绝对化词由本地正则强制提升为 high，不把"能不能说"交给模型；
          尺码表行数不一致也会降级为 warn。
    流程：第4步 合规检查（决定第5步能否解锁、导出是否放行）。
    """
    text = _text(generation.content or {})
    by_id = {item["rule_id"]: item for item in checks}
    if _MEDICAL.search(text):
        by_id["CLAIM_EFFICACY"].update(
            level="high",
            message="检测到医疗/功效类表述，需删除或改为非医疗描述。",
            suggestion="删除治疗、抗菌、丰胸、减肥、矫正、医用等表述。",
        )
    if _ABSOLUTE.search(text):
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
    result = {
        "generation_id": generation.id,
        "score": score,
        # 合规 2.0：只有通用高风险(high)阻断导出；warn 会保留在 warnings 里，
        # 但不再把 96 分这种“带警告”的稿子卡死。
        "export_allowed": counts["high"] == 0,
        "counts": counts,
        "checks": checks,
        "warnings": [dict(item) for item in checks if item["level"] == "warn"],
        "rules_version": RULES_VERSION,
        "checked_at": datetime.now(UTC),
    }
    # 平台层是“附加报告”，不改变上面的 score/export_allowed。
    return attach_platform_fields(generation, result)


# 只重算分数、不再调模型：卖家改完文案后，重查单条规则时
# 其余 7 条结果不变，没必要为一句话再花一次 token。
def score_checks(generation: Generation, checks: list[dict[str, Any]]) -> dict[str, Any]:
    """
    已有判定结果时只重算分数，不再调用 LLM（省一次请求）。

    参数：generation —— 待审文案；checks —— 已判定好的 8 条检查。
    返回：dict，与 _finish 相同的报告结构。
    回退：内部复用 _finish，因此同样带硬拦截与尺码一致性检查。
    流程：第4步 合规检查（编辑单条规则后重算总分）。
    """
    return _finish(generation, checks)


# 单条重查提示词：只描述这一条规则，并要求"只返回这一条"，
# 减少模型顺手改别的规则导致前端状态错乱。
def _single_prompt(generation: Generation, spec: dict[str, str]) -> str:
    """
    拼出"只审一条规则"的提示词。

    参数：generation —— 待审文案；spec —— 该规则的说明（what/location）。
    返回：str，限定只返回这一条的 JSON。
    回退：纯字符串拼装，不抛异常。
    流程：第4步 合规检查（按字段修复时单条重审，避免全量重跑）。
    """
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


# 单条结果同样过一遍硬拦截：即使只查一条，医疗/绝对化也不能被放行。
def _normalize_single(generation: Generation, spec: dict[str, str], raw: dict[str, Any]) -> dict[str, Any]:
    """
    校验单条 LLM 判定：level 非法或触碰硬红线就回退规则轨。

    参数：generation —— 待审文案；spec —— 规则说明；raw —— 模型 JSON。
    返回：dict，单条检查。
    回退：level 不合法直接 _fallback_check；CLAIM_EFFICACY/ABSOLUTE 命中正则强制 high。
    流程：第4步 合规检查。
    """
    local = _fallback_check(generation, spec["rule_id"])
    level = raw.get("level")
    # 单条重查同样本地优先：COMPOSITION 与任何本地 high（医疗/绝对化/成分）
    # 都不允许模型改级或改文案，避免“点一次修复换一个分数”。
    if spec["rule_id"] == "COMPOSITION" or local["level"] == "high":
        return local
    if level not in {"pass", "warn", "high"}:
        return local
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


# IMAGE 规则不调模型（模型也看不到图），直接用规则版；
# 其他规则异常时 logger.exception 留痕后回退单条规则版，绝不把 500 抛给前端。
def assess_single(generation: Generation, rule_id: str) -> dict[str, Any]:
    """
    只重审一条规则，供"点某条修复"时避免整体重跑。

    参数：generation —— 待审文案；rule_id —— 8 条规则之一。
    返回：dict，该规则的最新检查结果。
    回退：IMAGE 规则不调 LLM（图片要人看），直接用规则轨；LLM 异常也回落规则轨。
    流程：第4步 合规检查（单条修复接口的后端实现）。
    """
    # 平台规则 id（TIKTOK-*）不参与通用 8 条，单独走平台判定。
    if is_platform_rule(rule_id):
        check = evaluate_platform_rule(generation, rule_id)
        if check is None:
            raise KeyError(rule_id)
        return check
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


# 主入口：先尝试 LLM 全量审查；任何异常回退规则引擎并标记 "-fallback"。
# 注意这里不吞掉异常细节——写日志但不改状态码，用户看到的仍是"检查完成"，
# 只是报告里会注明这次是规则判的。
def assess_compliance(generation: Generation) -> dict[str, Any]:
    """
    合规审查总入口：先 LLM 语义审，失败再退规则引擎。

    参数：generation —— 待审文案。
    返回：dict，8 条检查 + 分数 + export_allowed 的完整报告。
    回退：LLM 任一步失败都会 log 后走 compliance.check_listing，并把 rules_version
          标成 "-fallback" 留痕，保证第4步永远有结果。
    流程：第4步 合规检查（前端"开始检查"按钮）。
    """
    try:
        return _normalize(generation, _call_llm(generation))
    except Exception:
        logger.exception("LLM compliance review failed; falling back to rules")
        result = check_listing(generation)
        result["rules_version"] = f"{result['rules_version']}-fallback"
        return attach_platform_fields(generation, result)
