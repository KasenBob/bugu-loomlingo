"""中文导读
--------
LLM 合规判定的四个边界：缺失规则要补齐、医疗宣称硬拦截、默认尺码表不误报、
LLM 失败要降级到规则版。全部用 ``monkeypatch`` 替换 ``_call_llm``，不发真实请求。
"""

from app.models import Generation, Product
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


def test_women_prompt_uses_waist_hip_measure_terms() -> None:
    """女裤 LLM 合规提示词不能要求下胸围/上胸围（P1-4）。"""
    product = Product(
        id="p-women-llm",
        sku="WP-LLM",
        title="女裤",
        garment_type="women_panty",
        attributes={},
    )
    generation = _generation("Measure your waist and hip before ordering.")
    generation.product = product
    prompt = compliance_llm._prompt(generation)
    assert "腰围/臀围" in prompt
    assert "下胸围/上胸围" not in prompt


def _pass_all() -> dict:
    return {
        "checks": [
            {"rule_id": spec["rule_id"], "level": "pass", "message": "ok", "suggestion": "keep"}
            for spec in compliance_llm.RULE_SPECS
        ]
    }


# 保护 LLM 输出的归一化：模型只回部分规则时，normalize 必须补齐 8 条、缺失按 100 分 pass。
# 为什么：少一条规则会让导出闸门误判为“未检查”，学生看到的分数也会跳变。
def test_normalize_fills_missing_rules(monkeypatch) -> None:
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    generation = _generation()
    generation.platform = "shopee"  # 只测通用 8 条；TikTok 平台硬闸门另测
    result = compliance_llm.assess_compliance(generation)
    assert len(result["checks"]) == 8
    assert result["score"] == 100
    assert result["export_allowed"] is True


# 保护硬拦截：医疗功效/绝对化用语（“抗菌治疗，永久有效”）即使 LLM 判 pass 也必须 high，
# 且 export_allowed=False。这是合规底线，不允许被模型“宽容”掉。
def test_medical_claim_cannot_pass(monkeypatch) -> None:
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: _pass_all())
    result = compliance_llm.assess_compliance(_generation("抗菌治疗，永久有效"))
    claim = next(item for item in result["checks"] if item["rule_id"] == "CLAIM_EFFICACY")
    assert claim["level"] == "high"
    assert result["export_allowed"] is False


# 保护默认尺码表的误报修复：文案里只有数字尺码表时，SIZE_CHART 的 warn 要改回 pass。
# 为什么：模板生成的 listing 都长这样，误报会让每一件样衣都过不了第 4 步。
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


# 保护降级路径：LLM 调用抛异常时回退规则版，rules_version 以 -fallback 结尾。
# 为什么：现场断网/欠费不能阻断主流程，但必须让前端能看出“这是兜底结果”。
def test_llm_failure_falls_back(monkeypatch) -> None:
    def boom(generation):
        raise RuntimeError("no key")

    monkeypatch.setattr(compliance_llm, "_call_llm", boom)
    result = compliance_llm.assess_compliance(_generation())
    assert result["rules_version"].endswith("-fallback")


def test_medical_claim_overrides_llm_warn(monkeypatch) -> None:
    """硬红线不能被模型降级：LLM 判 warn 也要升为 high。"""
    raw = _pass_all()
    for item in raw["checks"]:
        if item["rule_id"] == "CLAIM_EFFICACY":
            item.update(level="warn", message="疑似功效词")
    monkeypatch.setattr(compliance_llm, "_call_llm", lambda generation: raw)
    result = compliance_llm.assess_compliance(_generation("antibacterial treatment"))
    claim = next(item for item in result["checks"] if item["rule_id"] == "CLAIM_EFFICACY")
    assert claim["level"] == "high"
    assert result["export_allowed"] is False


def test_bra_prompt_has_positive_terms() -> None:
    """文胸 prompt 同时给正例和裤装反例，避免模型默认写女裤/男裤。"""
    from app.services import llm

    product = Product(
        id="p-bra-prompt",
        sku="BRA-PROMPT",
        title="无钢圈文胸",
        garment_type="bra",
        attributes={"category": "文胸", "craft": "无钢圈"},
    )
    prompt = llm._prompt(
        product,
        "tiktok",
        "en",
        "stable",
        [],
        {"title": 200},
    )
    assert "这是文胸" in prompt
    assert "文胸正例参考" in prompt
    assert "不得出现女裤/男裤术语" in prompt
