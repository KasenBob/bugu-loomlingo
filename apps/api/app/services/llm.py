"""OpenAI 兼容的大模型文案客户端（默认 DeepSeek，可换任意兼容端点）。

【输入】
  generate_copy       商品事实（attributes + size_chart）、RAG 知识块、
                      平台/语言/版本（stable/social/promo）；
  translate_text      一段原文 + 目标语种；
  suggest_compliance_fix  违规文案 + 规则编号 + 平台/语言。
【输出】
  generate_copy  {title, bullets[], description, keywords[], model, usage,
                  latency_ms, cost, mock}；
  translate_text (译文, model)；纯本地判定时 model="local"（不花钱）；
  suggest_compliance_fix {rule_id, text|fabric/care, model, mock}。
【外部 API】DEEPSEEK_BASE_URL + /chat/completions（deepseek-chat，
        response_format=json_object，Bearer DEEPSEEK_API_KEY）。
【失败回退】两次尝试后仍失败抛 CopyGenerationError，由 content.py 回退
        模板文案；翻译在"空文本/已是目标语种"时直接返回原文不调用模型；
        合规修正失败时返回按规则写死的 fallback 句，前端永远有东西可点。
【六步位置】第 3 步「生成内容」的核心（标题/卖点/描述/关键词），
        第 4 步「合规检查」的"一键改写"建议，及详情页/套图的多语翻译。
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

# 模型偶尔把 JSON 包在说明文字或 ```json 围栏里，
# 先用这个正则抓最后一个 {...} 块，再做 json.loads；两层解析比严格要求
# 模型"只输出 JSON"更稳，因为提示词约束不是协议。
_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _mostly_chinese(text: str) -> bool:
    """判断文本是否以中文为主，而不是“混了一个中文词的泰文/英文”。"""
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return False
    cjk = sum(1 for c in chars if "\u4e00" <= c <= "\u9fff")
    return cjk >= 2 and cjk / len(chars) >= 0.12

# 各平台标题长度与卖点条数上限：写进提示词让模型一次写对，
# 同时 _normalize 再硬截断一次——模型不完全听话，代码必须兜住。
PLATFORM_LIMITS = {
    "tiktok": {"title": 80, "bullets": 5, "keywords": 6},
    "shopee": {"title": 120, "bullets": 5, "keywords": 6},
    "lazada": {"title": 150, "bullets": 6, "keywords": 8},
}
# 语种代码 → 提示词里的人类可读名称（English/Bahasa Indonesia/ไทย），
# 模型对语言代码不敏感，对语言名敏感。
LANGUAGE_NAMES = {
    "en": "English",
    "id": "Bahasa Indonesia",
    "th": "ภาษาไทย",
    "zh": "中文",
}
# 三个版本的人设差异：稳健版不吹、种草版口语化、促销版强行动号召。
# 版本只影响语气，不影响事实；事实约束在 _prompt 的硬性规则里。
VARIANT_GUIDE = {
    "stable": "稳健版：专业克制，先功能后证据，不制造紧迫感，不写折扣。",
    "social": "种草版：第一人称、场景化、像真实用户分享，但不夸张、不做功效承诺。",
    "promo": "促销版：可以有紧迫感和折扣信息，但必须真实、可证明，不能写绝对化用语。",
}


# 专用异常：调用方（content.py）只捕获这一种就够，能把"模型没写好"
# 和"程序写错了"分开，避免 except Exception 掩盖真正的 bug。
class CopyGenerationError(RuntimeError):
    """文案模型调用失败或 JSON 不可用时抛出；由此区分“模型失败”和“程序 bug”。"""


# 把结构化属性压成"模型能直接引用的事实清单"：
# 只挑识别/人工确认过的字段，卖点按 / 拆开；没有的字段不出现，
# 从源头上减少"没给的信息模型自己编"的机会。
def _facts(product: Product) -> dict[str, Any]:
    """
    把商品 8 项属性与卖家资料里的原产地压成"事实清单"，供提示词逐条引用。

    参数：product —— 商品，读取 attributes.items（兼容 dict/字符串两种老格式）。
    返回：dict，字段名 → 属性值；缺失的属性给空串而不是省略。
    回退：不抛异常，格式异常时按空值处理，保证提示词结构稳定。
    流程：第3步 生成内容。
    """
    attributes = product.attributes or {}
    items = attributes.get("items", {}) if isinstance(attributes, dict) else {}

    def value(key: str, default: str = "") -> Any:
        """从属性 items 中安全取一个字段值；缺失或结构不对时返回默认值。"""
        item = items.get(key)
        if isinstance(item, dict):
            return item.get("value", default)
        return default

    if getattr(product, "garment_type", "bra") in {"women_panty", "men_panty"}:
        # 女裤只给 8 个女裤字段；不传 cup/strap/lace，避免模型把
        # “没有给的事实”当成可自由发挥的空间，编出文胸卖点。
        return {
            "sku": product.sku,
            "title": product.title,
            "origin_country": str(getattr(product, "origin_country", "") or "").strip(),
            "category": value("category"),
            "waist_type": value("waist_type"),
            "fit": value("fit"),
            "fabric": value("fabric"),
            "craft": value("craft"),
            "style": value("style"),
            "gusset": value("gusset"),
            "selling_points": value("selling_points", []),
            "size_chart": attributes.get("size_chart", [])
            if isinstance(attributes, dict)
            else [],
        }

    return {
        "sku": product.sku,
        "title": product.title,
        "origin_country": str(getattr(product, "origin_country", "") or "").strip(),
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


# 提示词 = 角色 + 事实 + 知识库 + 平台/语言/版本 + 7 条硬性规则 + 输出格式。
# 7 条规则各自对应一类线上事故：
# ① 不编造未提供参数（虚假宣传）；② 不做医疗/功效承诺（平台下架）；
# ③ 不用绝对化用语（广告法）；④ 稳健版禁促销词（品牌调性）；
# ⑤ 外语不得夹中文（模型偷懒）；⑥ 只输出 JSON（可解析）；
# ⑦ 原产地只能来自商品事实 origin_country，有值必须写、空值不得编造。
def _prompt(
    product: Product,
    platform: str,
    language: str,
    variant: str,
    sources: list[dict[str, Any]],
    limits: dict[str, int],
    zh_content: dict[str, Any] | None = None,
) -> str:
    """
    拼出文案生成提示词：事实 + 知识库片段 + 平台限制 + 三版本人设。

    参数：product —— 商品；platform/language/variant —— 目标平台、语言、版本；
          sources —— 检索到的知识库片段（最多取 4 条）；limits —— 平台字数上限；
          zh_content —— 同一平台/版本的中文原稿（title/bullets/description/keywords），
          非中文语言有值时要求以它为唯一事实与术语基准翻译/改写，避免中/外语各写各的。
    返回：str，要求模型只输出约定 JSON 键。
    回退：纯字符串拼装；知识库为空时不塞空段落；zh_content 为空时退回只看商品事实。
    流程：第3步 生成内容。
    """
    facts = json.dumps(_facts(product), ensure_ascii=False, indent=2)
    origin_country = str(getattr(product, "origin_country", "") or "").strip()
    is_women = getattr(product, "garment_type", "bra") == "women_panty"
    is_men = getattr(product, "garment_type", "bra") == "men_panty"
    role = (
        "你是普宁女裤产业带的出海文案编辑"
        if is_women
        else "你是普宁男裤产业带的出海文案编辑"
        if is_men
        else "你是普宁内衣产业带的出海文案编辑"
    )
    extra_rule = (
        "\n8. 这是女裤：不得出现文胸术语（杯型、罩杯、肩带、钢圈、聚拢、下胸围、上胸围、bra、cup、underwire）。"
        if is_women
        else "\n8. 这是男裤：只用 waistband（腰头）、care label（洗标）、pouch/U-pouch（囊袋）、leg opening（裤脚）；不得出现文胸/女裤术语（back neck、neck label、neckline、bra、underwire、cup、women's、panty、女裤、胸围、下胸围）。版型只用平角裤/三角裤/运动/宽松。\n9. 面料为“其他”时只写 fabric composition as per care label，禁止编造百分比或具体纤维。"
        if is_men
        else "\n8. 这是文胸：可以使用文胸术语（杯型/罩杯、肩带、花边、钢圈、聚拢、下胸围/上胸围、bra、cup、underwire、push-up）；不得出现女裤/男裤术语（裤脚、囊袋、裆部、腰头、U凸、平角裤、三角裤、男士）。\n9. 文胸正例参考：3/4 杯无钢圈文胸、固定肩带、蕾丝花边、聚拢/承托；但只能写商品事实里已有的属性，不得编造。"
    )
    # 原产地由商品事实决定：有真实值就必须写进描述，没有值就明确禁止编造。
    # 不能做成固定“Made in China”，否则非中国产地的商品会生成虚假原产地。
    origin_rule = (
        "\n7. 原产地：商品事实中的 origin_country 为"
        f"“{origin_country}”，description 必须明确写出该国家/地区的原产地或制造地"
        "（按目标语言写，中文如“原产地：<中文国名>”或“<中文国名>制造”，"
        "外文如 Made in <country> / Country of Origin: <country>）；"
        "不得只写城市/工厂，不得写成其他国家，也不得编造进口商信息。"
        if origin_country
        else "\n7. 原产地：商品事实未提供 origin_country，不得编造原产地、制造国或进口商信息，"
        "description 中不要写此类信息。"
    )
    source_lines = (
        "\n".join(
            f"- {item.get('code', '')} {item.get('title', '')}：{item.get('note', '')}"
            for item in sources[:4]
        )
        or "- 无"
    )
    # 中文原稿只在“翻译/改写外语”时提供：它是同一平台同一版本刚生成或已复用的中文版本，
    # 让外文有确定的术语和卖点来源，而不是第二次独立发挥；原稿缺字段也不报错，
    # 模型仍能用上面的商品事实补齐，所以这里只透传存在的字段。
    zh_block = ""
    if zh_content:
        zh_payload = {
            key: zh_content.get(key)
            for key in ("title", "bullets", "description", "keywords")
            if zh_content.get(key)
        }
        if zh_payload:
            zh_block = f"""
【中文原稿（唯一事实与术语基准，必须以此为底稿翻译/改写为 {LANGUAGE_NAMES.get(language, "English")}）】
{json.dumps(zh_payload, ensure_ascii=False, indent=2)}
【中文原稿使用规则】
1. 必须完整、忠实地翻译原稿的标题、卖点、描述与关键词，不得增删卖点、数字、尺码、成分比例或改变商品属性。
2. 原稿没有的认证、销量、功效、促销承诺一律不得补充。
3. 关键词按目标语言的搜索习惯翻译，字段结构保持不变。
4. 外语里不得出现中文。
"""
    return f"""{role}。请根据商品事实和知识库，写一套 {LANGUAGE_NAMES.get(language, "English")} 商品文案。

【商品事实】
{facts}

【知识库依据】
{source_lines}
{zh_block}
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
6. 只输出 JSON，不要 markdown，不要解释。{origin_rule}{extra_rule}

【输出格式】
{{
  "title": "标题",
  "bullets": ["卖点1", "卖点2", "卖点3", "卖点4", "卖点5"],
  "description": "60-90 词描述",
  "keywords": ["kw1", "kw2", "kw3", "kw4", "kw5", "kw6"]
}}"""


# 解析层做三件事：剥 ``` 围栏、正则截取 {...}、失败转 CopyGenerationError。
# 任何一步失败都带原始片段，方便排查"这次模型到底说了什么"。
def _parse_json(content: str) -> dict[str, Any]:
    """
    从模型回复里抠出 JSON（容忍 ``` 围栏与前后废话）。

    参数：content —— 模型返回的文本。
    返回：dict，解析出的 JSON 对象。
    回退：找不到 JSON、解析失败、不是对象都抛 CopyGenerationError，
          由 generate_copy 重试一次，最终由 content 层回落模板。
    流程：第3步 生成内容。
    """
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


# 把模型输出收紧成"能直接写进 listing"的形状：
# 标题非空、卖点≥3、描述≥20 字、关键词≥3 个，缺一条就报错让上层重试；
# 超过平台上限不是报错而是截断（内容够用优先于严格）；
# 外语结果里出现中文说明模型没按语言写，这种必须报错重试。
def _normalize(
    payload: dict[str, Any], language: str, limits: dict[str, int]
) -> dict[str, Any]:
    """
    校验并裁剪模型输出：字段是否齐全、长度是否超平台限制、语言是否混入中文。

    参数：payload —— 模型 JSON；language —— 目标语言；limits —— 平台字数上限。
    返回：dict，可直接入库的文案字段。
    回退：缺 title/卖点不足/描述太短/关键词不足/英文里出现中文都抛 CopyGenerationError，
          交由上层重试或模板兜底；超长字段按平台限制截断。
    流程：第3步 生成内容。
    """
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
    if language in {"en", "id", "th"} and _CJK.search(combined):
        raise CopyGenerationError("英文/印尼语/泰语文案里出现中文")

    return {
        "title": title,
        "bullets": bullets,
        "description": description.strip(),
        "keywords": keywords,
    }


# 请求层：部分 OpenAI 兼容端点不支持 response_format=json_object，
# 返回 400 且错误信息提到该字段时，去掉字段重发一次——
# 用一次探测换"换模型/换代理也能跑"的兼容性。
def _post(body: dict[str, Any], settings: Any) -> dict[str, Any]:
    """
    POST 到 DeepSeek chat/completions，兼容不支持 response_format 的网关。

    参数：body —— 请求体；settings —— 含 base_url/key/model/超时的配置。
    返回：dict，响应 JSON。
    回退：若网关对 response_format 报 400，去掉该字段重发一次；其余错误 raise_for_status。
    流程：第3步 生成内容（所有 DeepSeek 调用的公共出口）。
    """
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


# 兼容 content 为字符串或 [{type:text, text:...}] 两种返回形态。
def _message_content(payload: dict[str, Any]) -> str:
    """
    从 chat/completions 响应里取出第一条文本回复。

    参数：payload —— 响应 JSON。
    返回：str，模型正文。
    回退：没有 choices 或内容为空抛 CopyGenerationError（视为本次生成失败）。
    流程：第3步 生成内容。
    """
    choices = payload.get("choices") or []
    if not choices:
        raise CopyGenerationError("模型没有返回 choices")
    content = choices[0].get("message", {}).get("content", "")
    if not isinstance(content, str) or not content.strip():
        raise CopyGenerationError("模型返回内容为空")
    return content


# 按官方 token 单价估算成本并 round 到 4 位：文案页要显示"这次花了多少钱"，
# 教学项目也借此说明 LLM 成本是可变成本。
def _cost(usage: dict[str, Any], settings: Any) -> float:
    """
    按 DeepSeek 的 token 单价估算本次调用成本（人民币）。

    参数：usage —— 响应里的 prompt/completion tokens；settings —— 单价配置。
    返回：float，四舍五入到分。
    回退：usage 缺失按 0 处理，不抛异常（成本只用于展示）。
    流程：第3步 生成内容（成本可观测性）。
    """
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    return round(
        prompt / 1_000_000 * settings.deepseek_input_price_cny_per_million
        + completion / 1_000_000 * settings.deepseek_output_price_cny_per_million,
        4,
    )


# 主流程：temperature 0.6（要一点文采但不能飘）、json_object 输出；
# 两次尝试，第一次失败后把"上一次输出不可用"追加进消息再试，
# 比原样重试成功率更高；仍失败抛 CopyGenerationError。
def generate_copy(
    product: Product,
    platform: str,
    language: str,
    variant: str,
    sources: list[dict[str, Any]] | None = None,
    zh_content: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    DeepSeek 生成整篇文案；任何失败都抛错，让 content 层回落模板。

    参数：product —— 商品事实来源；platform/language/variant —— 目标；
          sources —— RAG 检索结果（写进提示词并回填到 sources 字段）；
          zh_content —— 可选中文原稿，外语生成时并入提示词作为翻译/改写底稿。
    返回：dict：listing 字段 + model/cost_cny/latency_ms/mock=False/usage。
    回退：未配置 key 直接抛 CopyGenerationError；失败重试一次（第二次提示词追加纠错），
          两次都失败抛错，由 build_listing 记录 fallback_reason 并给模板稿。
    流程：第3步 生成内容。
    """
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
                    product,
                    platform,
                    language,
                    variant,
                    sources or [],
                    limits,
                    zh_content=zh_content,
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


TEACHER_STYLE_GUIDE = {
    "listing_short": "短商品 listing：像电商标题+短卖点，40–120 个中文字符，信息密度高但不堆砌关键词。",
    "detail_long": "详情页长文案：120–260 个中文字符，分句介绍品类、材质、工艺、版型/穿着场景，语气客观。",
    "buyer_colloquial": "买家口语分享：50–160 个中文字符，第一人称、像真实买家评价，口语自然，不夸张、不做医疗或绝对化承诺。",
}


def generate_teacher_text(
    style: str,
    facts: list[dict[str, str]],
    feedback: str | None = None,
) -> tuple[str, str]:
    """调用 DeepSeek 生成一条教师语料正文（只生成自然语言，不生成实体/关系）。

    参数:
        style: listing_short / detail_long / buyer_colloquial；
        facts: 由标注属性确定性抽出的 [{"label": "杯型", "value": "3/4 杯"}, ...]；
        feedback: 上一次生成缺事实/校验失败时，作为重试提示追加给模型。
    返回:
        (text, model_name)。
    异常:
        未配置 key、网络/JSON/空文本失败统一抛 CopyGenerationError，调用方按
        “单条失败不写库；全失败 502”处理，绝不返回假文本。
    """
    settings = get_settings()
    if not settings.deepseek_api_key.strip():
        raise CopyGenerationError("DEEPSEEK_API_KEY 未配置")
    guide = TEACHER_STYLE_GUIDE.get(style)
    if guide is None:
        raise CopyGenerationError(f"未知教师语料风格：{style}")
    fact_lines = "\n".join(
        f"{index}. {item['label']}：{item['value']}"
        for index, item in enumerate(facts, start=1)
    )
    prompt = f"""你是知识图谱抽取语料的教师模型，只负责写一条中文自然语言正文。
风格要求：{guide}

必须遵守：
1. 只写自然语言文本，不要输出 JSON 之外的解释。
2. 下列事实值必须完整出现在正文里，数字、字母和关键词不得改写；事实值中的空格/斜杠可以按中文习惯省略或调整（例如“3/4 杯”写成“3/4杯”也算覆盖）。禁止新增未列出的属性、卖点、认证、数字或品牌。
3. 文本长度必须控制在 20–300 个中文字符之间。
4. 不要编造商家的联系方式、价格、促销或平台认证。

事实清单（必须全部覆盖）：
{fact_lines}

只输出 JSON：{{"text": "最终文案"}}"""
    if feedback:
        prompt += f"\n\n上一次生成不合格：{feedback}\n请严格覆盖全部事实值后重写。"
    body: dict[str, Any] = {
        "model": settings.deepseek_model,
        "messages": [
            {"role": "system", "content": "你是严谨的教师语料生成器，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.7,
        "response_format": {"type": "json_object"},
    }
    payload = _post(body, settings)
    parsed = _parse_json(_message_content(payload))
    text = parsed.get("text")
    if not isinstance(text, str) or not text.strip():
        raise CopyGenerationError("教师模型返回缺少 text")
    return text.strip(), settings.deepseek_model


# 翻译入口只在两种“译文必然等于原文”的情况下本地直通：
# ① 空文本；② 目标就是中文且源文已以中文为主（回译中文时）——都标 model="local"。
# 不能因为“源文不含中文”就断定不用翻译：源文可能是印尼语/泰语/英语，
# 要译成其他外语或纠错时仍必须真调模型，否则会把原文原样当译文返回并伪装成功。
# 真调用时 temperature=0 求稳定；max_tokens 先 800 后 1200，
# 覆盖长描述被截断的情况；网络错误转成中文提示而不是抛英文栈。
def translate_text(text: str, target_language: str) -> tuple[str, str]:
    """
    把一段文本翻译成目标语言（只有空文本与“中文→中文”走本地直通）。

    参数：text —— 待翻译文本；target_language —— 目标语言代码（en/id/th/zh）。
    返回：(译文, 模型名)；未真正调用模型时模型名是 "local"（空文本/中文直通）。
    回退：目标就是中文且源文以中文为主时原样返回并标 local；
          其他情况（包括源文不含中文但目标为 en/id/th）都必须真调模型；
          LLM 重试一次仍失败抛 CopyGenerationError，调用方转 502 或批量 failed。
    流程：第5步 文案确认（保存人工修改时的翻译/中文回译）。
    """
    settings = get_settings()
    source = text.strip()
    if not source:
        return "", "local"
    if target_language == "zh" and _mostly_chinese(source):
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
        except Exception as exc:  # noqa: BLE001 - 翻译失败统一重试/回落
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
    if target_language in {"en", "id", "th"} and _CJK.search(translated):
        raise CopyGenerationError("翻译结果仍含中文，请调整原文后重试")
    if target_language == "zh" and not _CJK.search(translated):
        raise CopyGenerationError("翻译结果不是中文，请重试")
    return translated, settings.deepseek_model


# "只改这一条"的改写建议：rule_scope 明确只允许动触发规则的那部分，
# 防止模型顺手重写整篇导致卖家的其他修改丢失；
# 无 Key、超长（>120 字）、调用失败都返回 fallback 句式，
# 并标 mock=True，让前端知道这是规则模板不是模型建议。
def suggest_compliance_fix(
    product: Product,
    generation: Generation,
    rule_id: str,
    category: str,
    message: str,
    suggestion: str,
) -> dict[str, str]:
    """
    让模型基于商品事实给出中文修改建议，供运营一键采纳。

    参数：product —— 事实来源；generation —— 当前文案；rule_id/category/message/
          suggestion —— 被点开的那条合规问题。
    返回：dict[str, str]，中文草稿（text 或成分/洗护字段）。
    回退：未配置 key、解析失败、建议超 120 字都返回内置 fallback 文案，
          不阻塞运营；保存时再由 translate_text 翻成上架语言。
    流程：第4步 合规检查（问题卡片上的"帮我改"）。
    """
    settings = get_settings()
    facts = _facts(product)
    content = generation.content or {}
    origin_country = str(getattr(product, "origin_country", "") or "").strip()
    size_hint = (
        "亚洲尺码，购买前请测量腰围和臀围，并按尺码表选择。"
        if getattr(product, "garment_type", "bra") in {"women_panty", "men_panty"}
        else "亚洲尺码，购买前请测量下胸围和上胸围，并按尺码表选择。"
    )
    fallback_text = {
        "SIZE_CHART": size_hint,
        # 修复建议兜底也跟随卖家资料里的 origin_country；为空时保留原有
        # 普宁默认文案，让运营可以手改成真实产地，而不是固定写死中国。
        "ORIGIN": f"原产地：{origin_country}。" if origin_country else "中国广东普宁制造。",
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
    size_parts = (
        "腰围、臀围"
        if getattr(product, "garment_type", "bra") in {"women_panty", "men_panty"}
        else "下胸围、上胸围"
    )
    rule_scope = {
        "ORIGIN": (
            "只写原产地/制造商；国家/地区必须取自商品事实 origin_country"
            f"（{origin_country or '未提供'}），不得编造或写成其他国家；"
            "禁止提成分、尺码、功效、图片或其他规则。"
        ),
        "SIZE_CHART": f"只写{size_parts}的测量方法或亚洲码换算；禁止提原产地、成分、功效或其他规则，也不要使用另一品类的量体词。",
        "COMPOSITION": "只写纤维名称、百分比和洗护；禁止提原产地、尺码、功效或其他规则。",
        "CLAIM_EFFICACY": "只改写功效表述为舒适/支撑等非医疗说法；禁止提原产地、成分、尺码或其他规则。",
        "ABSOLUTE": "只改写绝对化用语；禁止提原产地、成分、尺码或其他规则。",
        "PROMO": "只改写促销/限时表述；禁止提原产地、成分、尺码或其他规则。",
        "IMAGE": "只写图片合规说明；禁止提原产地、成分、尺码或其他规则。",
        "IP": "只写知识产权合规说明；禁止提原产地、成分、尺码或其他规则。",
    }.get(rule_id, "只修改当前规则对应的内容，禁止提及其他规则。")
    persona = (
        "普宁男裤出海平台的合规文案助手"
        if getattr(product, "garment_type", "bra") == "men_panty"
        else "普宁内衣出海平台的合规文案助手"
    )
    prompt = f"""你是{persona}。只输出 JSON，不要解释、不要分析、不要列清单。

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
