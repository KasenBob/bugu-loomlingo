from app.models import Generation
from app.services.compliance import check_listing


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
