"""原产地纳入生成事实/提示词与修复建议的回归测试。"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models import Product
from app.services.llm import _facts, _prompt, suggest_compliance_fix


def _product(garment_type: str, origin_country: str | None) -> Product:
    """构造无数据库的最小商品；三品类共用同一组属性即可覆盖提示词分支。"""
    items = {
        "category": {"value": "文胸" if garment_type == "bra" else "裤装"},
        "cup": {"value": "3/4 杯"},
        "strap": {"value": "固定"},
        "lace": {"value": "蕾丝"},
        "waist_type": {"value": "中腰"},
        "fit": {"value": "平角裤"},
        "fabric": {"value": "锦纶/氨纶"},
        "craft": {"value": "无钢圈"},
        "style": {"value": "通勤"},
        "gusset": {"value": "囊袋"},
        "selling_points": {"value": ["透气", "舒适"]},
    }
    return Product(
        id=str(uuid4()),
        sku=f"ORIGIN-{uuid4().hex[:8]}",
        title="原产地回归测试款",
        garment_type=garment_type,
        origin_country=origin_country,
        attributes={"items": items},
    )


@pytest.mark.parametrize("garment_type", ["bra", "women_panty", "men_panty"])
def test_generation_facts_include_origin_country(garment_type: str) -> None:
    """三品类事实都必须带 origin_country，提示词才能引用真实产地。"""
    product = _product(garment_type, "China")
    assert _facts(product)["origin_country"] == "China"


@pytest.mark.parametrize("garment_type", ["bra", "women_panty", "men_panty"])
def test_prompt_requires_origin_when_product_has_origin(garment_type: str) -> None:
    """有原产地时必须要求写入 description，且不能只写城市/工厂。"""
    prompt = _prompt(
        _product(garment_type, "China"),
        "tiktok",
        "en",
        "stable",
        [],
        {"title": 80, "bullets": 5, "keywords": 6},
    )
    assert "origin_country" in prompt
    assert "China" in prompt
    assert "Made in" in prompt
    assert "Country of Origin" in prompt
    assert "不得只写城市/工厂" in prompt


@pytest.mark.parametrize("garment_type", ["bra", "women_panty", "men_panty"])
def test_prompt_forbids_inventing_origin_when_missing(garment_type: str) -> None:
    """未提供 origin_country 时不能默认编成中国产地。"""
    prompt = _prompt(
        _product(garment_type, None),
        "tiktok",
        "en",
        "stable",
        [],
        {"title": 80, "bullets": 5, "keywords": 6},
    )
    assert "未提供 origin_country" in prompt
    assert "不得编造原产地" in prompt
    assert "Made in" not in prompt


@pytest.mark.parametrize(
    ("origin_country", "expected"),
    [("Vietnam", "原产地：Vietnam。"), (None, "中国广东普宁制造。")],
)
def test_origin_fix_fallback_follows_product_origin_country(
    monkeypatch: pytest.MonkeyPatch,
    origin_country: str | None,
    expected: str,
) -> None:
    """无 Key 时修复建议的兜底文案也使用商品原产地，避免固定写死中国。"""
    product = _product("women_panty", origin_country)
    generation = SimpleNamespace(content={"description": "High-waist briefs."})
    monkeypatch.setattr(
        "app.services.llm.get_settings",
        lambda: SimpleNamespace(deepseek_api_key="", deepseek_model="test-model"),
    )
    suggestion = suggest_compliance_fix(
        product,
        generation,
        "ORIGIN",
        "原产地/认证",
        "未写原产地信息。",
        "补充原产地。",
    )
    assert suggestion["mock"] is True
    assert suggestion["text"] == expected
