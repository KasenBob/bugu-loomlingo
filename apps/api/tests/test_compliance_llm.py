from app.models import Generation
from app.services import compliance_llm


def _generation(description: str = "ผลิตในผู่หนิง กวางตุ้ง จีน") -> Generation:
    return Generation(
        id="g-llm",
        product_id="p-llm",
        platform="tiktok",
        language="th",
        variant="stable",
        content={
            "title": "บราไร้โครง",
            "description": description,
            "bullets": ["สบาย", "ระบายอากาศ", "สายปรับได้"],
            "keywords": ["บรา", "ไร้โครง", "สบาย"],
            "fabric": "ไนลอน 82% / สแปนเด็กซ์ 18%",
            "care": "ซักมือ",
        },
    )


def _pass_all() -> dict:
    return {
        "checks": [
            {"rule_id": spec["rule_id"], "level": "pass", "message": "ok", "suggestion": "keep"}
            for spec in compliance_llm.RULE_SPECS
        ]
    }


def test_normalize_fills_missing_rules(monkeypatch) -> None:
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    result = compliance_llm.assess_compliance(_generation())
    assert len(result["checks"]) == 8
    assert result["score"] == 100
    assert result["export_allowed"] is True


def test_medical_claim_cannot_pass(monkeypatch) -> None:
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    result = compliance_llm.assess_compliance(_generation("抗菌治疗，永久有效"))
    claim = next(item for item in result["checks"] if item["rule_id"] == "CLAIM_EFFICACY")
    assert claim["level"] == "high"
    assert result["export_allowed"] is False


def test_default_cm_size_chart_does_not_warn(monkeypatch) -> None:
    raw = _pass_all()
    for item in raw["checks"]:
        if item["rule_id"] == "SIZE_CHART":
            item.update(level="warn", message="缺 cm 单位")
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: raw)
    generation = _generation("Measure your underbust and bust before ordering.")
    generation.content["size_chart"] = [
        {"size": "S", "underbust": "68-72", "bust": "78-82"},
        {"size": "M", "underbust": "73-77", "bust": "83-87"},
    ]
    result = compliance_llm.assess_compliance(generation)
    size = next(item for item in result["checks"] if item["rule_id"] == "SIZE_CHART")
    assert size["level"] == "pass"
    assert result["score"] == 100


def test_llm_failure_falls_back(monkeypatch) -> None:
    def boom(generation):
        raise RuntimeError("no key")

    monkeypatch.setattr(compliance_llm, "_call_llm", boom)
    result = compliance_llm.assess_compliance(_generation())
    assert result["rules_version"].endswith("-fallback")
