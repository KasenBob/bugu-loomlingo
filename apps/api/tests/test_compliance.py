"""中文导读
--------
规则兜底版合规（不调 LLM）对“本地化写法”的兼容：尺码用本地度量词、原产地用本地语言，
都不应误报。fixture 是内存里的 ``Generation``，只填 content 片段。
"""

from app.models import Generation, Product
from app.services.compliance import check_listing
from app.services.compliance_llm import score_checks


def _generation(description: str, language: str) -> Generation:
    return Generation(
        id=f"g-{language}",
        product_id="p-size",
        platform="tiktok",
        language=language,
        variant="stable",
        content={
            "title": "Wireless bra",
            "description": description,
            "bullets": ["Soft", "Breathable", "Fixed straps"],
            "keywords": ["bra", "wireless", "soft"],
            "fabric": "Nylon 82% / Spandex 18%",
            "care": "Hand wash cold",
        },
    )


# 保护尺码规则的“本地说法”兼容：尺码表里写 cm/公分/นิ้ว/inci 等本地度量词时不算违规。
# fixture：_generation() 造一条内存 Generation，content 只放尺码表片段。
# 为什么断言 level=pass：误报会让正常文案卡在合规第 4 步出不去。
def test_size_rule_accepts_local_measurement_terms() -> None:
    for language, text in [
        ("en", "Measure your underbust and bust before ordering."),
        ("id", "Ukur lingkar dada dan lingkar bawah dada sebelum memesan."),
        ("th", "วัดรอบอกและใต้อกก่อนสั่งซื้อ"),
        ("zh", "下单前请测量下胸围和上胸围。"),
    ]:
        result = check_listing(_generation(text, language))
        size = next(item for item in result["checks"] if item["rule_id"] == "SIZE_CHART")
        assert size["level"] == "pass", (language, size)


def test_women_size_warning_suggestion_uses_waist_hip() -> None:
    """女裤尺码建议不能出现下胸围/上胸围，必须用腰围/臀围（P1-4）。"""
    product = Product(
        id="p-women-size",
        sku="WP-SIZE",
        title="女裤",
        garment_type="women_panty",
        attributes={},
    )
    generation = _generation("Soft brief for everyday wear.", "en")
    generation.product = product
    result = check_listing(generation)
    size = next(item for item in result["checks"] if item["rule_id"] == "SIZE_CHART")
    assert size["level"] == "warn"
    assert "waist" in size["suggestion"].lower()
    assert "underbust" not in size["suggestion"].lower()


# 保护原产地规则的翻译兼容：把“中国制造”翻成 en/id/th 后仍应通过。
# 为什么断言：合规要求是“信息存在”，不是“必须写中文”。
def test_origin_rule_accepts_local_translations() -> None:
    for language, text in [
        ("en", "Made in Puning, Guangdong, China."),
        ("id", "Dibuat di Puning, Guangdong, Tiongkok."),
        ("th", "ผลิตในเมืองผู่หนิง มณฑลกวางตุ้ง ประเทศจีน"),
        ("zh", "中国广东普宁制造。"),
    ]:
        result = check_listing(_generation(text, language))
        origin = next(item for item in result["checks"] if item["rule_id"] == "ORIGIN")
        assert origin["level"] == "pass", (language, origin)


def _score_fixture(level: str) -> dict:
    generation = _generation("Soft brief for everyday wear.", "en")
    generation.platform = "shopee"
    generation.product = Product(
        id="p-score",
        sku="SCORE-1",
        title="Test product",
        garment_type="bra",
        attributes={},
    )
    checks = [
        {"rule_id": rule_id, "level": "pass", "message": "ok", "suggestion": ""}
        for rule_id in (
            "TITLE_LENGTH",
            "CLAIM_EFFICACY",
            "ABSOLUTE",
            "SIZE_CHART",
            "FABRIC",
            "ORIGIN",
            "CARE",
            "KEYWORDS",
        )
    ]
    next(item for item in checks if item["rule_id"] == "ABSOLUTE")["level"] = level
    return score_checks(generation, checks)


def test_generic_compliance_warn_allows_export_but_high_blocks() -> None:
    """合规 2.0：通用 warn 只进 warnings，不阻断；通用 high 仍阻断导出。"""
    warn_result = _score_fixture("warn")
    assert warn_result["counts"]["high"] == 0
    assert warn_result["export_allowed"] is True
    assert warn_result["warnings"][0]["rule_id"] == "ABSOLUTE"

    high_result = _score_fixture("high")
    assert high_result["export_allowed"] is False
    assert high_result["warnings"] == []
