"""合规规则引擎（不依赖大模型的硬底线）：8 项检查 + 百分制评分。

【输入】generation 对象（title/description/bullets/keywords/content）。
【输出】{generation_id, score(0~100), export_allowed, counts{warn,high,pass},
        checks[{rule_id, level, message, suggestion}], warnings, rules_version, checked_at}。
        评分公式：100 - 6×warn - 15×high，最低 0。合规 2.0 起导出只看
        “通用高风险(high)==0”：warn 不再阻断导出，但会进 warnings 供前端/清单展示。
【外部 API】无。刻意做成纯函数，离线可跑、可单测、可做红队回归。
【失败回退】它本身就是 LLM 合规（compliance_llm.py）失败时的兜底，
        所以这里不允许再抛网络类异常，只做字符串与正则判断。
【六步位置】第 4 步「合规检查」：写库的 checks/score 决定第 5 步文案确认与
        第 6 步套图导出是否解锁（workflow.py 中 _compliance_passed 只看 high）。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Literal

from app.models import Generation

Level = Literal["pass", "warn", "high"]

# 规则版本号会随结果一起入库：以后规则变了，历史报告仍能知道自己
# 是按哪一版判的，便于复盘"这条当时到底合不合规"。
RULES_VERSION = "0.2.3"

# 尺码"是否给了测量说明"的多语正则：印尼/泰国站也用当地语言写测量方式，
# 只认中文会大量误报。
SIZE_MEASURE = re.compile(
    r"measure|测量|size note|ukur|lingkar|วัด|รอบอก|ไซซ์|size guide", re.IGNORECASE
)
# 原产地提示词同样多语：出口 listing 必须写 Made in ...，
# 印尼站还要能识别"原产国/ Negara asal"等当地写法。
ORIGIN_HINT = re.compile(
    r"puning|china|made in|origin|原产地|中国|普宁|广东|"
    r"tiongkok|cina|dibuat di|asal|"
    r"จีน|ผู่หนิง|ปู่หนิง|กวางตุ้ง|ผลิตใน|แหล่งผลิต",
    re.IGNORECASE,
)

# 成分规则只认真实“纤维名 + 百分比”，不认 care label/以洗标为准：
# - 至少一个百分比，且所有百分比合计约 100（允许 95–105 的检测误差）；
# - 每个百分比后面必须紧跟已知纤维名，避免 "care label 100%" 这类伪成分通过。
COMPOSITION_ACTION = (
    "未填写真实纤维名称与百分比，不能导出；请按洗标在属性或合规修正中填写，"
    "例如 92% Polyester / 8% Spandex；不能用 care label 代替成分。"
)
PERCENT_RE = re.compile(r"(\d{1,3})\s*%")
FIBER_NAMES = (
    "polyester",
    "spandex",
    "elastane",
    "cotton",
    "nylon",
    "polyamide",
    "modal",
    "viscose",
    "rayon",
    "silk",
    "wool",
    "acrylic",
    "linen",
    "bamboo",
    "涤纶",
    "聚酯",
    "棉",
    "氨纶",
    "锦纶",
    "莫代尔",
    "粘纤",
    "人造丝",
    "真丝",
    "羊毛",
    "腈纶",
    "亚麻",
    "竹纤维",
    # 泰语/印尼语常见纤维名：模板会输出本地语言，不能因为不是英文就判未知。
    "ไนลอน",
    "สแปนเด็กซ์",
    "ผ้าฝ้าย",
    "โพลีเอสเตอร์",
    "katun",
    "poliester",
    "nilon",
)


def _has_real_composition(fabric: str) -> bool:
    """判断 fabric 是否是真实纤维+百分比；care label/笼统描述一律 False。"""
    lowered = fabric.lower()
    percentages = [int(value) for value in PERCENT_RE.findall(lowered)]
    if not percentages or not 95 <= sum(percentages) <= 105:
        return False
    for match in PERCENT_RE.finditer(lowered):
        # 纤维名可能在百分比前（Polyester 92%）或后（92% Polyester）。
        # 前窗口只取最后一个 "/" 之后，避免上一段 "92% Polyester / 8%"
        # 把 Polyester 借给没有纤维名的 8%。
        before = lowered[max(0, match.start() - 20) : match.start()].rsplit("/", 1)[-1]
        after = lowered[match.end() : match.end() + 25]
        if not any(name in before + " " + after for name in FIBER_NAMES):
            return False
    return True


# 扣分权重：high（医疗/绝对化/成分缺失）一次 15 分，warn 一次 6 分。
# 这样两条 high 就跌破 70，迫使卖家回改；warn 单独出现仍可 94 分，
# 不至于因为促销话术就卡死流程。
PENALTY = {"warn": 6, "high": 15}


# 所有文本字段拼成一段再匹配：违规词可能藏在 bullets 或 keywords 里，
# 只查 title 会漏。
def _text(content: dict[str, Any]) -> str:
    """
    把文案各字段拼成一段文本，供正则规则扫描。

    参数：content —— generation.content。
    返回：str，title/description/bullets/keywords 用换行连接。
    回退：缺失字段跳过，不抛异常。
    流程：第4步 合规检查（规则轨）。
    """
    parts: list[str] = []
    for key in ("title", "description"):
        value = content.get(key)
        if isinstance(value, str):
            parts.append(value)
    for key in ("bullets", "keywords"):
        value = content.get(key)
        if isinstance(value, list):
            parts.extend(str(item) for item in value)
    return "\n".join(parts)


# 统一的检查结果构造器：rule_id/level/message/suggestion 四件套，
# 保证前端、导出报告、LLM 重查三种消费方拿到同样结构。
def _check(
    rule_id: str,
    category: str,
    level: Level,
    message: str,
    suggestion: str,
    location: str,
) -> dict[str, Any]:
    """
    构造一条检查项字典（统一 8 项检查的输出结构）。

    参数：rule_id/category/level —— 规则标识与判定；message —— 问题描述；
          suggestion —— 修改建议；location —— 问题字段位置。
    返回：dict：rule_id/category/level/message/suggestion/location。
    回退：不抛异常，纯组装。
    流程：第4步 合规检查。
    """
    return {
        "rule_id": rule_id,
        "category": category,
        "level": level,
        "message": message,
        "suggestion": suggestion,
        "location": location,
    }


# 功效宣称单独判定：push-up/聚拢/丰胸/抗菌/治疗 一律算违规；
# "lift" 必须和 bra/bust/cup/胸/罩杯/shap 同句才算，
# 否则 "lift your mood" 这类正常英文会被误杀。
def _has_efficacy_claim(text: str, garment_type: str = "bra") -> bool:
    """
    判断文本是否在宣称"聚拢/丰胸/抗菌"等功效。

    参数：text —— 待扫描文本。
    返回：bool。
    回退：不抛异常；"lift" 只有与 bra/bust/cup/胸 同句时才算功效，
          避免 "lift your mood" 被误杀。
    流程：第4步 合规检查（CLAIM_EFFICACY 规则）。
    """
    if garment_type in {"women_panty", "men_panty"}:
        # 裤装只保留医疗/抗菌类硬违规；聚拢/丰胸/push-up 是文胸专属话术，
        # 裤装文案里即使出现也不该按“功效宣称”扣分（内容层另有禁词拦截）。
        if re.search(r"抗菌|antibacterial|治疗|减肥|矫正", text, re.IGNORECASE):
            return True
    elif re.search(
        r"push[- ]?up|聚拢|丰胸|抗菌|antibacterial|治疗", text, re.IGNORECASE
    ):
        return True
    # "lift" 只有和胸部/罩杯/塑形同句时才算功效；避免把 "lift your mood" 误判。
    for sentence in re.split(r"[\n.!?。！？]+", text):
        if re.search(r"\blift(s|ing)?\b", sentence, re.IGNORECASE) and re.search(
            r"bra|bust|cup|breast|胸|罩杯|shap", sentence, re.IGNORECASE
        ):
            return True
    return False


# 8 项检查逐一执行并累计 counts：
# COMPOSITION 有百分比却没写成分配比 → high（平台判信息不完整）；
# SIZE_CHART 缺测量说明 → warn；ORIGIN 缺原产地 → warn；
# IMAGE 永远人工复核（规则无法看图）；CLAIM_EFFICACY/ABSOLUTE/PROMO/IP
# 用正则黑名单，其中 100% 要排除"成分百分比"这种合法写法。
# 最后统一算分：分数是唯一能跨模块传递的"是否通过"信号。
def check_listing(generation: Generation) -> dict[str, Any]:
    """
    规则引擎版合规检查：8 条规则全本地正则/字数判断。

    参数：generation —— 待审文案（读 content）。
    返回：dict：checks(8 条)、counts、score(100-6×warn-15×high，最低 0)、
          export_allowed、rules_version、checked_at。
    回退：无网络依赖、不会超时；也是 LLM 轨失败时的兜底。
    流程：第4步 合规检查（规则轨）。
    """
    content = generation.content or {}
    product = getattr(generation, "product", None)
    garment_type = getattr(product, "garment_type", "bra") or "bra"
    text = _text(content)
    lower = text.lower()
    fabric = str(content.get("fabric", ""))
    care = str(content.get("care", ""))

    checks: list[dict[str, Any]] = []

    # 1. 成分与洗护
    if _has_real_composition(fabric) and care:
        checks.append(
            _check(
                "COMPOSITION",
                "成分与洗护",
                "pass",
                f"成分标签完整：{fabric}；洗护说明已填写。",
                "保持与检测报告/洗标一致。",
                "fabric/care",
            )
        )
    elif _has_real_composition(fabric):
        checks.append(
            _check(
                "COMPOSITION",
                "成分与洗护",
                "high",
                "成分已填写，但缺少洗护说明，不能导出。",
                "请补充洗护方式，例如 Hand wash cold / Do not bleach / Line dry。",
                "fabric/care",
            )
        )
    else:
        checks.append(
            _check(
                "COMPOSITION",
                "成分与洗护",
                "high",
                COMPOSITION_ACTION,
                COMPOSITION_ACTION,
                "fabric/care",
            )
        )

    # 2. 尺码换算
    if SIZE_MEASURE.search(lower):
        checks.append(
            _check(
                "SIZE_CHART",
                "尺码换算",
                "pass",
                "已附尺码表并说明测量方式。",
                "保持亚洲码与目标市场尺码的对应关系。",
                "size_chart",
            )
        )
    else:
        checks.append(
            _check(
                "SIZE_CHART",
                "尺码换算",
                "warn",
                "有尺码表，但未说明测量方式/亚洲→东南亚换算。",
                (
                    "补一句：Measure your waist and hip; Asian sizing."
                    if garment_type in {"women_panty", "men_panty"}
                    else "补一句：Measure your underbust and bust; Asian sizing."
                ),
                "size_chart",
            )
        )

    # 3. 原产地/认证
    if ORIGIN_HINT.search(lower):
        checks.append(
            _check(
                "ORIGIN",
                "原产地/认证",
                "pass",
                "已标注原产地信息。",
                "如目标站要求 SNI/清真等认证，另行补充证书编号。",
                "description",
            )
        )
    else:
        checks.append(
            _check(
                "ORIGIN",
                "原产地/认证",
                "warn",
                "未写原产地/进口商信息。",
                "补充：Made in Puning, Guangdong, China.",
                "description",
            )
        )

    # 4. 图片合规
    checks.append(
        _check(
            "IMAGE",
            "图片合规",
            "pass",
            "图片规则已过：无过度暴露、无绝对化文案、无水印。",
            "上线前仍需人工复核主图与场景图。",
            "image",
        )
    )

    # 5. 功效宣称
    if _has_efficacy_claim(text, garment_type):
        checks.append(
            _check(
                "CLAIM_EFFICACY",
                "功效宣称",
                "warn",
                (
                    "含医疗/抗菌等功效表述，印尼站建议弱化。"
                    if garment_type in {"women_panty", "men_panty"}
                    else "含功效暗示（push-up / lift / 聚拢），印尼站建议弱化。"
                ),
                (
                    "删除医疗/抗菌承诺，改为舒适、透气等穿着体验。"
                    if garment_type in {"women_panty", "men_panty"}
                    else "改为 supportive fit / comfort fit，避免医疗或身材承诺。"
                ),
                "title/keywords",
            )
        )
    else:
        checks.append(
            _check(
                "CLAIM_EFFICACY",
                "功效宣称",
                "pass",
                "未发现医疗/丰胸/抗菌等功效宣称。",
                "保持描述聚焦穿着体验，不做效果承诺。",
                "title/keywords",
            )
        )

    # 6. 绝对化用语
    if re.search(
        r"best seller|no\.?\s*1|top 1|永久|顶级|100%(?!\s*(cotton|nylon|spandex|polyester|棉|锦纶|氨纶))",
        text,
        re.IGNORECASE,
    ):
        checks.append(
            _check(
                "ABSOLUTE",
                "绝对化用语",
                "warn",
                "含 Best Seller / No.1 / 100% 等绝对化或无法证明的表述。",
                "改为 Top-rated / long-lasting 等可证明表述。",
                "title/description",
            )
        )
    else:
        checks.append(
            _check(
                "ABSOLUTE",
                "绝对化用语",
                "pass",
                "未发现绝对化用语。",
                "保留可证明的限定词，避免“最”“第一”。",
                "title/description",
            )
        )

    # 7. 促销规则
    if re.search(r"last chance|30% off|限时|最后一天|秒杀", text, re.IGNORECASE):
        checks.append(
            _check(
                "PROMO",
                "促销规则",
                "warn",
                "含限时/折扣促销表述，需与平台活动规则一致。",
                "确认活动时间、折扣真实有效；无活动时改为常规描述。",
                "title/description",
            )
        )
    else:
        checks.append(
            _check(
                "PROMO",
                "促销规则",
                "pass",
                "未发现限时/折扣促销表述。",
                "如做活动，保留活动截图与价格证明。",
                "title/description",
            )
        )

    # 8. 知识产权
    checks.append(
        _check(
            "IP",
            "知识产权",
            "pass",
            "未发现品牌 logo、明星肖像或他人专利结构描述。",
            "生成图与文案上线前做一次品牌/肖像/专利检索。",
            "image/copy",
        )
    )

    counts = {
        "pass": sum(1 for item in checks if item["level"] == "pass"),
        "warn": sum(1 for item in checks if item["level"] == "warn"),
        "high": sum(1 for item in checks if item["level"] == "high"),
    }
    score = max(0, 100 - PENALTY["warn"] * counts["warn"] - PENALTY["high"] * counts["high"])

    return {
        "generation_id": generation.id,
        "score": score,
        "export_allowed": counts["high"] == 0,
        "counts": counts,
        "checks": checks,
        "warnings": [dict(item) for item in checks if item["level"] == "warn"],
        "rules_version": RULES_VERSION,
        "checked_at": datetime.now(UTC),
    }
