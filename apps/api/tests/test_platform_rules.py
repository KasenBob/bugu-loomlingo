"""TikTok Shop 平台规则接入的单元测试。

覆盖四件事：TikTok 平台规则能加载并带来源、违规文案能命中、非 TikTok 明确
fallback、单条重查能返回平台规则。通用 8 条规则仍单独断言，防止平台层悄悄
改变原有评分/checks 形状。
"""

from datetime import UTC, datetime
from pathlib import Path

from app.models import ComplianceManualReview, Generation, Product, ProductImage
from app.services import compliance_llm, platform_rules
from app.services.platform_rules import (
    attach_platform_fields,
    evaluate_platform_rule,
    evaluate_platform_rules,
    platform_rule_ids,
    platform_rules_version,
)


def _generation(
    *,
    platform: str = "tiktok",
    title: str = "Seamless High-Waist Brief with Cotton Gusset",
    description: str = (
        "Measure your waist and hip before ordering. Made in China. "
        "Soft stretch fabric keeps its shape through the day."
    ),
    origin: str | None = "China",
    region: str = "TH",
) -> Generation:
    """构造一条不依赖数据库的 generation；origin=None 用于测试缺失产地。"""
    product = Product(
        id="p-platform",
        sku="PLATFORM-1",
        title="测试款",
        garment_type="women_panty",
        image_url="/media/cover.png",
        market_region=region,
        attributes={
            "items": {"fabric": {"value": "Nylon 82% / Spandex 18%"}},
            "country_of_origin": origin,
        }
        if origin
        else {"items": {"fabric": {"value": "Nylon 82% / Spandex 18%"}}},
    )
    generation = Generation(
        id="g-platform",
        product_id=product.id,
        platform=platform,
        language="en",
        variant="stable",
        market_region=region,
        content={
            "title": title,
            "description": description,
            "bullets": ["Soft stretch fabric", "Cotton gusset"],
            "keywords": ["women brief", "cotton gusset"],
            "fabric": "Nylon 82% / Spandex 18%",
            "care": "Hand wash cold / Line dry",
            "size_chart": [
                {"size": "S", "waist": "62-66 cm", "hip": "86-90 cm"},
                {"size": "M", "waist": "67-71 cm", "hip": "91-95 cm"},
            ],
        },
    )
    generation.product = product
    return generation


def _pass_all() -> dict:
    return {
        "checks": [
            {"rule_id": spec["rule_id"], "level": "pass", "message": "ok", "suggestion": "keep"}
            for spec in compliance_llm.RULE_SPECS
        ]
    }


def test_tiktok_platform_checks_are_traceable(monkeypatch) -> None:
    """TikTok 平台检查独立于通用 8 条，并带 rule_id/来源/版本。"""
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    result = compliance_llm.assess_compliance(_generation())

    expected_rules_file = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "data"
        / "platform_rules"
        / "tiktok.rules.json"
    )
    assert platform_rules._load()[2] == str(expected_rules_file)
    assert result["platform"] == "tiktok"
    assert result["platform_fallback"] is False
    assert result["rules_version"] == platform_rules_version()
    assert len(result["checks"]) == 8  # 通用规则形状不变
    assert result["platform_checks"]
    assert result["rules_applied"]
    assert {item["rule_id"] for item in result["platform_checks"]} <= set(platform_rule_ids())
    for item in result["platform_checks"]:
        assert item["platform"] == "tiktok"
        assert item["source_url"].startswith("https://")
        assert item["source_title"]
        assert item["effective_date"]
        assert item["confidence"] in {"official", "supplemental", "interpreted"}
    assert result["rule_sources"]
    assert result["platform_score"] is not None


def test_tiktok_rule_hits_absolute_claim(monkeypatch) -> None:
    """Best Seller/100% 必须命中 TikTok 绝对化规则，平台分不能仍为满分。"""
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    result = compliance_llm.assess_compliance(_generation(title="Best Seller 100% Seamless Brief"))

    hit = next(
        item for item in result["platform_checks"] if item["rule_id"] == "TIKTOK-ABSOLUTE-001"
    )
    assert hit["level"] == "high"
    assert hit["platform"] == "tiktok"
    assert result["platform_export_allowed"] is False
    assert result["platform_score"] < 100
    # 通用规则仍按原逻辑（本地绝对化也会判 high），平台层只做附加、不重算通用 score。
    assert result["score"] == 85
    assert result["counts"]["high"] == 1


def test_non_tiktok_platform_falls_back_explicitly(monkeypatch) -> None:
    """Shopee/Lazada 没有官方规则表，响应必须标 generic fallback，不能冒充 TikTok。"""
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    result = compliance_llm.assess_compliance(_generation(platform="shopee"))

    assert result["platform"] == "shopee"
    assert result["platform_fallback"] is True
    assert result["platform_checks"] == []
    assert result["platform_score"] == result["score"]
    assert result["rules_version"].startswith("generic-")
    assert len(result["rules_applied"]) == 8


def test_platform_rule_can_be_rechecked_alone(monkeypatch) -> None:
    """单条重查要认识 TIKTOK-*，并返回同样的来源字段。"""
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    generation = _generation(title="Best Seller 100% Seamless Brief")

    check = evaluate_platform_rule(generation, "TIKTOK-ABSOLUTE-001")
    assert check is not None
    assert check["rule_id"] == "TIKTOK-ABSOLUTE-001"
    assert check["level"] == "high"

    single = compliance_llm.assess_single(generation, "TIKTOK-ABSOLUTE-001")
    assert single["rule_id"] == "TIKTOK-ABSOLUTE-001"
    assert single["platform"] == "tiktok"


def test_title_max_length_rule_boundaries() -> None:
    """标题 255 字符 pass，300 字符命中 TITLE-FORMAT-002（warn，建议缩短）。"""
    ok = evaluate_platform_rule(_generation(title="A" * 255), "TIKTOK-TITLE-FORMAT-002")
    assert ok is not None
    assert ok["level"] == "pass"

    over = evaluate_platform_rule(_generation(title="A" * 300), "TIKTOK-TITLE-FORMAT-002")
    assert over is not None
    assert over["level"] == "warn"
    assert "255" in over["message"]
    assert "缩短" in over["suggestion"]
    assert over["platform"] == "tiktok"
    assert over["source_url"].startswith("https://partner.tiktokshop.com/")


def test_composition_high_still_attaches_platform_fields(monkeypatch) -> None:
    """通用 COMPOSITION=high 的早退路径也必须带 TikTok 平台字段，不能丢平台报告。"""
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    generation = _generation()
    generation.content["fabric"] = ""  # 成分缺失，规则轨直接 high + 早退
    result = compliance_llm.assess_compliance(generation)

    composition = next(item for item in result["checks"] if item["rule_id"] == "COMPOSITION")
    assert composition["level"] == "high"
    assert result["platform"] == "tiktok"
    assert result["platform_fallback"] is False
    assert result["platform_checks"]
    assert result["rules_version"] == platform_rules_version()
    assert result["platform_score"] is not None


def _image(width: int = 800, height: int = 800) -> ProductImage:
    return ProductImage(
        id="img-platform",
        product_id="p-platform",
        image_url="/media/cover.png",
        filename="cover.png",
        kind="upload",
        source="upload",
        sort_order=0,
        width_px=width,
        height_px=height,
    )


def _check(result: dict, rule_id: str) -> dict:
    return next(item for item in result["platform_checks"] if item["rule_id"] == rule_id)


def test_region_filters_tiktok_rules_without_pretending_us_rules_apply() -> None:
    """TH 不跑 US-only 规则；US 不跑五国通用规则；被过滤规则必须有记录。"""
    th = _generation(region="TH")
    th_report = evaluate_platform_rules(th)
    assert th_report["market_region"] == "TH"
    assert "TIKTOK-COMPOSITION-003" in th_report["rules_not_applicable"]
    assert "TIKTOK-COMPOSITION-001" in th_report["rules_applied"]

    us = _generation(region="US")
    us_report = evaluate_platform_rules(us)
    assert us_report["market_region"] == "US"
    assert "TIKTOK-COMPOSITION-001" in us_report["rules_not_applicable"]
    assert "TIKTOK-IMAGE-001" in us_report["rules_not_applicable"]
    assert "TIKTOK-ORIGIN-001" in us_report["rules_applied"]


def test_global_region_requires_market_selection() -> None:
    """t88：TikTok 未选市场不能按 GLOBAL 全量规则误判，直接字段提示并阻断。"""
    report = evaluate_platform_rules(_generation(region="GLOBAL"))
    assert report["market_region_required"] is True
    assert report["platform_export_allowed"] is False
    assert report["platform_checks"] == []
    assert report["rules_applied"] == []
    assert report["platform_error"] and "market_region" in report["platform_error"]


def test_missing_data_goes_to_rules_skipped_with_field_reasons() -> None:
    """没有图片宽高时不能伪造 pass，skipped 详情必须点名缺哪些字段。"""
    report = evaluate_platform_rules(_generation(region="TH"))
    assert "TIKTOK-IMAGE-001" in report["rules_skipped"]
    assert "TIKTOK-IMAGE-001" not in report["rules_applied"]
    detail = next(
        item for item in report["rules_skipped_details"] if item["rule_id"] == "TIKTOK-IMAGE-001"
    )
    assert detail["reason"] == "missing_data"
    assert {"image.width", "image.height"} <= set(detail["missing_fields"])
    assert "不是通过" in detail["detail"]


def test_image_dimensions_are_read_from_product_images() -> None:
    generation = _generation(region="TH")
    generation.product.images = [_image(800, 800)]
    report = evaluate_platform_rules(generation)
    dimension = _check(report, "TIKTOK-IMAGE-001")
    assert dimension["level"] == "pass"
    count = _check(report, "TIKTOK-IMAGE-003")
    assert count["level"] == "pass"
    assert "image.width" not in report["rules_skipped_details"][0]["missing_fields"]


def test_explicit_empty_video_list_is_pass() -> None:
    """t118：卖家明确没有视频（videos=[]）时 IMAGE-004 仍 pass。"""
    empty = _generation(region="TH")
    empty.content["videos"] = []
    empty_report = evaluate_platform_rules(empty)
    video = _check(empty_report, "TIKTOK-IMAGE-004")
    assert video["level"] == "pass"
    assert "TIKTOK-IMAGE-004" not in empty_report["rules_skipped"]


def test_missing_video_source_is_skipped_not_pass() -> None:
    """t118：没有采集视频数据源时不能伪装成“明确无视频”，规则应进入人工复核。"""
    missing = evaluate_platform_rules(_generation(region="TH"))
    assert "TIKTOK-IMAGE-004" in missing["rules_skipped"]
    detail = next(
        item for item in missing["rules_skipped_details"] if item["rule_id"] == "TIKTOK-IMAGE-004"
    )
    assert detail["reason"] == "missing_data"
    video_fields = {"video.list", "video.count", "video.size_bytes"}
    assert video_fields <= set(detail["missing_fields"])
    assert video_fields <= set(detail["manual_fields"])
    assert "不是通过" in detail["detail"]

    # 单条重查也使用同一口径：缺视频数据源是 skipped，不是 pass。
    single = evaluate_platform_rule(_generation(region="TH"), "TIKTOK-IMAGE-004")
    assert single is not None
    assert single["skipped"] is True
    assert video_fields <= set(single["missing_fields"])


def test_origin_certification_rule_only_applies_to_regulated_categories() -> None:
    """t81：普通服装缺认证不应 high；受管制品类缺认证才判 high。"""
    for garment_type in ("bra", "women_panty", "men_panty"):
        ordinary = _generation(region="ID")
        ordinary.product.garment_type = garment_type
        origin = _check(evaluate_platform_rules(ordinary), "TIKTOK-ORIGIN-003")
        assert origin["level"] == "pass"

    managed = _generation(region="ID")
    managed.product.garment_type = "food_and_beverages"
    report = evaluate_platform_rules(managed)
    assert _check(report, "TIKTOK-ORIGIN-003")["level"] == "high"

    certified = _generation(region="ID")
    certified.product.garment_type = "food_and_beverages"
    certified.product.certifications = "BPOM 认证"
    assert _check(evaluate_platform_rules(certified), "TIKTOK-ORIGIN-003")["level"] == "pass"


def test_origin_certification_rejects_invalid_documents() -> None:
    """受管制品类：过期、占位或状态无效的证书不能作为放行证据。"""
    expired = _generation(region="ID")
    expired.product.garment_type = "food_and_beverages"
    expired.product.certifications = [
        {"cert_type": "BPOM", "cert_no": "BPOM-1", "expires_on": "2000-01-01"}
    ]
    assert _check(evaluate_platform_rules(expired), "TIKTOK-ORIGIN-003")["level"] == "high"

    placeholder = _generation(region="ID")
    placeholder.product.garment_type = "food_and_beverages"
    placeholder.product.certifications = ["BPOM 认证已过期"]
    assert _check(evaluate_platform_rules(placeholder), "TIKTOK-ORIGIN-003")["level"] == "high"

    revoked = _generation(region="ID")
    revoked.product.garment_type = "food_and_beverages"
    revoked.product.certifications = [
        {"cert_type": "BPOM", "cert_no": "BPOM-2", "status": "revoked"}
    ]
    assert _check(evaluate_platform_rules(revoked), "TIKTOK-ORIGIN-003")["level"] == "high"

    # 只有证书类型、没有编号/凭证的空壳文档不算有效证据。
    empty_document = _generation(region="ID")
    empty_document.product.garment_type = "food_and_beverages"
    empty_document.product.certifications = [{"cert_type": "BPOM", "status": "valid"}]
    assert _check(evaluate_platform_rules(empty_document), "TIKTOK-ORIGIN-003")["level"] == "high"


def test_origin_certification_accepts_valid_structured_document() -> None:
    """受管制品类：证书在有效期内且覆盖要求 token（BPOM / SPP-IRT）时 pass。"""
    valid = _generation(region="ID")
    valid.product.garment_type = "food_and_beverages"
    valid.product.certifications = [
        {
            "cert_type": "BPOM",
            "cert_no": "BPOM-123",
            "expires_on": "2099-12-31",
            "status": "valid",
        }
    ]
    assert _check(evaluate_platform_rules(valid), "TIKTOK-ORIGIN-003")["level"] == "pass"

    # PIRT 是 SPP-IRT 的常见简称，不应把合规卖家误判成无证。
    valid.product.certifications = [
        {"cert_type": "PIRT", "cert_no": "PIRT-1", "expires_on": "2099-12-31"}
    ]
    assert _check(evaluate_platform_rules(valid), "TIKTOK-ORIGIN-003")["level"] == "pass"


def test_origin_claim_requires_valid_supporting_evidence() -> None:
    """普通品类无证书不误报；但出现 BPOM/HALAL 等宣称时必须提供有效证据。"""
    claimed = _generation(region="ID", title="BPOM certified seamless brief")
    assert _check(evaluate_platform_rules(claimed), "TIKTOK-ORIGIN-003")["level"] == "high"

    # 无关证书不能给 BPOM 宣称背书。
    claimed.product.certifications = ["GOTS 认证"]
    assert _check(evaluate_platform_rules(claimed), "TIKTOK-ORIGIN-003")["level"] == "high"

    # 有效期内的 BPOM 证书可以覆盖该宣称。
    claimed.product.certifications = [
        {"cert_type": "BPOM", "cert_no": "BPOM-9", "expires_on": "2099-01-01"}
    ]
    assert _check(evaluate_platform_rules(claimed), "TIKTOK-ORIGIN-003")["level"] == "pass"


def test_promo_reference_data_not_required_without_promo() -> None:
    """t81：无促销/价格宣称时参考价与活动记录可空；有促销才要求。"""
    generation = _generation(region="TH")
    generation.product.currency = "THB"
    generation.product.price = 299
    generation.product.sale_price = 199
    generation.product.shipping_fee = 0
    generation.product.tax = 0
    report = evaluate_platform_rules(generation)
    assert _check(report, "TIKTOK-PROMO-002")["level"] == "pass"
    assert _check(report, "TIKTOK-PROMO-003")["level"] == "pass"

    promo = _generation(
        region="TH", title="Lowest price today", description="Limited time sale."
    )
    promo.product.currency = "THB"
    promo.product.price = 299
    promo.product.sale_price = 199
    promo.product.shipping_fee = 0
    promo.product.tax = 0
    promo_report = evaluate_platform_rules(promo)
    assert "TIKTOK-PROMO-002" in promo_report["rules_skipped"]
    assert "TIKTOK-PROMO-003" in promo_report["rules_skipped"]


def test_manual_missing_data_is_named_in_skipped_details() -> None:
    """t81：无法自动获取的数据必须点名“人工未提供”，不能静默 skipped。"""
    report = evaluate_platform_rules(_generation(region="TH"))
    detail = next(
        item for item in report["rules_skipped_details"] if item["rule_id"] == "TIKTOK-IMAGE-007"
    )
    assert "image.visual_analysis" in detail["missing_fields"]
    assert "image.visual_analysis" in detail["manual_fields"]
    assert "人工未提供" in detail["detail"]
    assert detail["field_reasons"]["image.visual_analysis"] == "人工未提供"


def test_video_size_over_limit_hits_after_metadata_write() -> None:
    generation = _generation(region="TH")
    generation.content["videos"] = [
        {"url": "/media/v.mp4", "size_bytes": 6 * 1024 * 1024}
    ]
    report = evaluate_platform_rules(generation)
    check = _check(report, "TIKTOK-IMAGE-004")
    assert check["level"] == "warn"


def test_single_rule_missing_data_marks_skipped_not_pure_pass() -> None:
    check = evaluate_platform_rule(_generation(region="TH"), "TIKTOK-IMAGE-001")
    assert check is not None
    assert check["skipped"] is True
    assert {"image.width", "image.height"} <= set(check["missing_fields"])


def test_single_rule_respects_region_not_applicable() -> None:
    check = evaluate_platform_rule(_generation(region="US"), "TIKTOK-COMPOSITION-001")
    assert check is not None
    assert check["applicable"] is False
    assert "不适用于当前市场" in check["message"]


def _platform_report(**overrides) -> dict:
    report = {
        "platform": "tiktok",
        "platform_checks": [],
        "platform_score": 100,
        "platform_export_allowed": True,
        "platform_fallback": False,
        "rules_version": "tiktok-test",
        "rule_sources": [],
        "rules_applied": [],
        "rules_skipped": [],
        "rules_skipped_details": [],
        "rules_not_applicable": [],
        "market_region": "GLOBAL",
        "platform_skipped": 0,
        "manual_review_required": False,
        "manual_fields": [],
        "manual_review_rule_ids": [],
        "manual_review_warning": None,
        "platform_blocking_skipped": [],
    }
    report.update(overrides)
    return report


def test_platform_reference_does_not_override_generic_export_when_data_missing(
    monkeypatch,
) -> None:
    """合规 2.0：平台缺数据/未实现 skipped 只作为参考，不改变通用 export_allowed。"""
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    result = compliance_llm.assess_compliance(_generation(region="TH"))
    assert result["checks"] and all(item["level"] == "pass" for item in result["checks"])
    assert result["platform_export_allowed"] is False
    assert result["export_allowed"] is True
    assert result["reference_only"] is True
    assert result["platform_blocking_skipped"]
    assert result["manual_fields"]
    assert "人工复核项未自动验证" in result["manual_review_warning"]


def test_platform_reference_manual_confirmation_is_advisory(monkeypatch) -> None:
    """合规 2.0：人工待确认项只记录状态，不阻断通用导出。"""
    monkeypatch.setattr(
        "app.services.platform_rules.evaluate_platform_rules",
        lambda generation: _platform_report(
            platform_skipped=1,
            manual_review_required=True,
            manual_fields=["image.visual_analysis"],
            manual_review_rule_ids=["TIKTOK-IMAGE-005"],
            manual_review_warning="人工复核项未自动验证：image.visual_analysis。",
            rules_skipped=["TIKTOK-IMAGE-005"],
        ),
    )
    generation = _generation()
    generic = {
        "score": 100,
        "export_allowed": True,
        "counts": {"pass": 8, "warn": 0, "high": 0},
        "checks": [],
        "rules_version": "generic-test",
        "checked_at": None,
    }
    result = attach_platform_fields(generation, dict(generic))
    assert result["export_allowed"] is True
    assert result["reference_only"] is True
    assert result["manual_review_required"] is True
    assert result["manual_review_confirmed"] is False
    assert result["manual_review_pending_rule_ids"] == ["TIKTOK-IMAGE-005"]
    assert result["manual_fields"] == ["image.visual_analysis"]
    assert "人工复核项未自动验证" in result["manual_review_warning"]

    generation.manual_reviews = [
        ComplianceManualReview(
            id="review-1",
            generation_id=generation.id,
            rule_id="TIKTOK-IMAGE-005",
            fields=["image.visual_analysis"],
            confirmed_by="管理员",
            status="confirmed",
        )
    ]
    confirmed_result = attach_platform_fields(generation, dict(generic))
    assert confirmed_result["export_allowed"] is True
    assert confirmed_result["manual_review_confirmed"] is True
    assert confirmed_result["manual_review_pending_rule_ids"] == []
    assert confirmed_result["manual_reviews"][0]["rule_id"] == "TIKTOK-IMAGE-005"

    # t93 + 合规 2.0：撤销/驳回只认 confirmed 作为确认状态，不阻断通用导出；
    # 审计字段仍同步进平台参考报告。
    generation.manual_reviews[0].status = "revoked"
    generation.manual_reviews[0].revoked_by = "复核员"
    generation.manual_reviews[0].revoked_at = datetime.now(UTC)
    generation.manual_reviews[0].review_note = "复核有误"
    revoked_result = attach_platform_fields(generation, dict(generic))
    assert revoked_result["export_allowed"] is True
    assert revoked_result["manual_review_confirmed"] is False
    assert revoked_result["manual_review_pending_rule_ids"] == ["TIKTOK-IMAGE-005"]
    assert revoked_result["manual_reviews"][0]["status"] == "revoked"
    assert revoked_result["manual_reviews"][0]["revoked_by"] == "复核员"
    assert revoked_result["manual_reviews"][0]["review_note"] == "复核有误"


def test_origin_columns_drive_origin_rules_and_skip_reason_is_supplementable() -> None:
    """t88：原产地/进口商读 Product 列；缺字段 skipped 并提示“可补录”。"""
    generation = _generation(region="ID", origin=None)
    generation.product.origin_country = "China"
    generation.product.imported_goods = "Yes"
    generation.product.attributes = {"items": {"fabric": {"value": "Nylon 82% / Spandex 18%"}}}
    report = evaluate_platform_rules(generation)
    assert "TIKTOK-ORIGIN-002" in report["rules_applied"]
    assert _check(report, "TIKTOK-ORIGIN-002")["level"] == "pass"

    missing = _generation(region="ID", origin=None)
    missing.product.origin_country = "China"
    missing.product.attributes = {"items": {"fabric": {"value": "Nylon 82% / Spandex 18%"}}}
    missing_report = evaluate_platform_rules(missing)
    assert "TIKTOK-ORIGIN-002" in missing_report["rules_skipped"]
    detail = next(
        item
        for item in missing_report["rules_skipped_details"]
        if item["rule_id"] == "TIKTOK-ORIGIN-002"
    )
    assert "product.imported_goods" in detail["missing_fields"]
    assert detail["field_reasons"]["product.imported_goods"] == "未提供（可补录）"
    assert "product.imported_goods" not in detail["manual_fields"]


def test_seller_contact_fields_drive_ip003_instead_of_manual_skip() -> None:
    """t88：卖家联系人/电话/邮箱/地址/回复时效齐全时 IP-003 真正执行，不再因缺店铺数据跳过。"""
    generation = _generation(region="TH")
    generation.product.ocr_text = "No visible text"
    generation.product.contact_name = "Seller Chen"
    generation.product.contact_phone = "+66 2 000 0000"
    generation.product.contact_email = "seller@example.com"
    generation.product.contact_address = "Bangkok 10110, Thailand"
    generation.product.response_time = "24 hours"
    report = evaluate_platform_rules(generation)
    assert "TIKTOK-IP-003" in report["rules_applied"]
    assert _check(report, "TIKTOK-IP-003")["level"] == "pass"

    partial = _generation(region="TH")
    partial.product.ocr_text = "No visible text"
    partial.product.contact_name = "Seller Chen"
    partial_report = evaluate_platform_rules(partial)
    assert "TIKTOK-IP-003" in partial_report["rules_skipped"]
    detail = next(
        item
        for item in partial_report["rules_skipped_details"]
        if item["rule_id"] == "TIKTOK-IP-003"
    )
    assert "store.contact_email" in detail["missing_fields"]
    assert detail["field_reasons"]["store.contact_email"] == "未提供（可补录）"
    assert "store.contact_email" not in detail["manual_fields"]


def test_price_history_and_activity_fields_are_used_by_promo_rules() -> None:
    """t88：补全价格历史/市场参考/活动后，有促销宣称也不跳过 PROMO-002/003。"""
    generation = _generation(
        region="TH", title="Seamless Brief", description="Limited time sale."
    )
    generation.product.currency = "THB"
    generation.product.price = 299
    generation.product.sale_price = 199
    generation.product.shipping_fee = 0
    generation.product.tax = 0
    generation.product.market_reference_price = 250
    generation.product.price_history = [{"date": "2026-11-01", "price": 299}]
    generation.product.activity_record = {"activity": "11.11", "price": 199}
    report = evaluate_platform_rules(generation)
    assert "TIKTOK-PROMO-002" in report["rules_applied"]
    assert "TIKTOK-PROMO-003" in report["rules_applied"]
    assert _check(report, "TIKTOK-PROMO-002")["level"] == "pass"
    assert _check(report, "TIKTOK-PROMO-003")["level"] == "pass"


def test_single_rule_with_global_region_is_not_evaluated_as_any_market() -> None:
    check = evaluate_platform_rule(_generation(region="GLOBAL"), "TIKTOK-ORIGIN-001")
    assert check is not None
    assert check["skipped"] is True
    assert check["applicable"] is False
    assert "未选择 TikTok 目标市场" in check["message"]


def _composition_generation(
    fabric: str, attributes: dict | None | None = None
) -> Generation:
    """构造 US 生成记录，专门测 COMPOSITION-003（仅 US 适用）。"""
    generation = _generation(region="US")
    generation.content["fabric"] = fabric
    if attributes is None:
        generation.product.attributes = {"items": {"fabric": {"value": fabric}}}
    else:
        generation.product.attributes = attributes
    return generation


def _composition_check(generation: Generation) -> dict:
    report = evaluate_platform_rules(generation)
    return next(
        item
        for item in report["platform_checks"]
        if item["rule_id"] == "TIKTOK-COMPOSITION-003"
    )


def test_composition_003_single_material_does_not_false_positive() -> None:
    """单材质（100% 棉）不误报；不因没有 shell/lining 字样扣分。"""
    check = _composition_check(_composition_generation("100% cotton"))
    assert check["level"] == "pass"


def test_composition_003_multi_material_unlayered_warns() -> None:
    """cotton + polyester 并列但无分层/主次/比例 → warn，并给可执行建议。"""
    check = _composition_check(_composition_generation("cotton and polyester"))
    assert check["level"] == "warn"
    assert "多种材质" in check["message"]
    assert "里料" in check["suggestion"] or "主成分" in check["suggestion"]


def test_composition_003_layered_or_primary_secondary_passes() -> None:
    """shell/lining 分层或主/次成分标注 → pass。"""
    layered = _composition_check(
        _composition_generation("Shell: 100% cotton; Lining: 100% polyester")
    )
    assert layered["level"] == "pass"

    primary = _composition_check(
        _composition_generation("Primary: cotton; Secondary: polyester")
    )
    assert primary["level"] == "pass"

    ratio = _composition_check(_composition_generation("95% cotton, 5% elastane"))
    assert ratio["level"] == "pass"


def test_composition_003_attributes_layer_labels_count() -> None:
    """fabric 简短但 attributes 已写面料/里料 → 视为已分层，pass。"""
    generation = _composition_generation(
        "cotton blend",
        {"items": {"composition": {"value": "面料：棉；里料：涤纶"}}},
    )
    check = _composition_check(generation)
    assert check["level"] == "pass"


def test_composition_003_ignores_non_composition_evidence() -> None:
    """style.evidence 里的“面料”不能当作分层标签，真实多材质仍应 warn。"""
    generation = _composition_generation(
        "100% cotton with polyester trim",
        {"items": {"style": {"value": "运动", "evidence": "网眼面料与功能性结构"}}},
    )
    check = _composition_check(generation)
    assert check["level"] == "warn"
    assert "多种材质" in check["message"]


def test_composition_003_missing_fabric_is_skipped_not_pass() -> None:
    """缺 fabric 进入 skipped 详情，绝不伪造 pass。"""
    generation = _composition_generation(" ")
    report = evaluate_platform_rules(generation)
    assert "TIKTOK-COMPOSITION-003" in report["rules_skipped"]
    assert "TIKTOK-COMPOSITION-003" not in report["rules_applied"]
    detail = next(
        item
        for item in report["rules_skipped_details"]
        if item["rule_id"] == "TIKTOK-COMPOSITION-003"
    )
    assert detail["reason"] == "missing_data"
    assert "content.fabric" in detail["missing_fields"]
