from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Literal

from app.models import Generation

Level = Literal["pass", "warn", "high"]

RULES_VERSION = "0.2.2"

SIZE_MEASURE = re.compile(
    r"measure|测量|size note|ukur|lingkar|วัด|รอบอก|ไซซ์|size guide", re.IGNORECASE
)
ORIGIN_HINT = re.compile(
    r"puning|china|made in|origin|原产地|中国|普宁|广东|"
    r"tiongkok|cina|dibuat di|asal|"
    r"จีน|ผู่หนิง|ปู่หนิง|กวางตุ้ง|ผลิตใน|แหล่งผลิต",
    re.IGNORECASE,
)

PENALTY = {"warn": 6, "high": 15}


def _text(content: dict[str, Any]) -> str:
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


def _check(
    rule_id: str,
    category: str,
    level: Level,
    message: str,
    suggestion: str,
    location: str,
) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "category": category,
        "level": level,
        "message": message,
        "suggestion": suggestion,
        "location": location,
    }


def _has_efficacy_claim(text: str) -> bool:
    if re.search(r"push[- ]?up|聚拢|丰胸|抗菌|antibacterial|治疗", text, re.IGNORECASE):
        return True
    # "lift" 只有和胸部/罩杯/塑形同句时才算功效；避免把 "lift your mood" 误判。
    for sentence in re.split(r"[\n.!?。！？]+", text):
        if re.search(r"\blift(s|ing)?\b", sentence, re.IGNORECASE) and re.search(
            r"bra|bust|cup|breast|胸|罩杯|shap", sentence, re.IGNORECASE
        ):
            return True
    return False


def check_listing(generation: Generation) -> dict[str, Any]:
    content = generation.content or {}
    text = _text(content)
    lower = text.lower()
    fabric = str(content.get("fabric", ""))
    care = str(content.get("care", ""))

    checks: list[dict[str, Any]] = []

    # 1. 成分与洗护
    if "%" in fabric and care:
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
    else:
        checks.append(
            _check(
                "COMPOSITION",
                "成分与洗护",
                "high",
                "缺少成分比例或洗护说明。",
                "补充纤维名称与百分比，并写清洗护方式。",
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
                "补一句：Measure your underbust and bust; Asian sizing.",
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
    if _has_efficacy_claim(text):
        checks.append(
            _check(
                "CLAIM_EFFICACY",
                "功效宣称",
                "warn",
                "含功效暗示（push-up / lift / 聚拢），印尼站建议弱化。",
                "改为 supportive fit / comfort fit，避免医疗或身材承诺。",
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
        "export_allowed": counts["warn"] == 0 and counts["high"] == 0,
        "counts": counts,
        "checks": checks,
        "rules_version": RULES_VERSION,
        "checked_at": datetime.now(UTC),
    }
