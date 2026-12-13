"""中文导读
--------
正面装饰 / 背面内衬识别的纯函数与降级路径：
模型输出归一化（类型白名单、布尔值重算）、提示词分流的三种情况
（背面独有、前后同款、正面装饰/logo）、识别失败时不阻断生成。
不访问网络、不建库；真实调用证据见 docs/evidence/visual-detail/。
"""

from __future__ import annotations

from app.services.visual_detail import (
    DECORATION_TYPES,
    DETAIL_TYPES,
    _normalize,
    build_detail_policy,
    build_model_detail_prompt,
)


# 74d 的真实返回样本（2026-12-13 实跑，qwen3.7-plus）：
# 白点被正确归入 back_only，正面只剩 logo；has_front_decoration 必须为 False，
# 否则生成提示词会走“保留正面装饰”分支，反而把白点画回胸前。
def test_normalize_74d_dots_are_back_only():
    analysis = _normalize(
        {
            "front_details": [
                {"type": "logo", "description": "右胸 CG 字母标志", "location": "杯面"}
            ],
            "back_only_details": [
                {
                    "type": "rhinestone",
                    "description": "领口内侧后片白色点状装饰",
                    "location": "领口内侧",
                }
            ],
            "has_front_decoration": True,  # 模型自报不可信，必须由服务层重算
            "confidence": 2,
            "evidence": "白点只透过领口可见",
        }
    )

    assert analysis["has_front_decoration"] is False
    assert analysis["has_front_logo"] is True
    assert [d["type"] for d in analysis["back_only_details"]] == ["rhinestone"]
    assert analysis["confidence"] == 1.0


# 非法类型/脏字段要被丢掉或兜底，而不是原样进提示词：
# type 不在白名单直接丢弃，description/location 缺失给默认文案。
def test_normalize_drops_unknown_type_and_fills_defaults():
    analysis = _normalize(
        {
            "front_details": [
                {"type": "sequin", "description": "亮片"},
                {"type": "print", "description": "", "location": ""},
            ],
            "back_only_details": ["纯描述字符串", {"description": "没有 type 的脏数据"}],
            "confidence": "0.82",
        }
    )

    assert [d["type"] for d in analysis["front_details"]] == ["print"]
    assert analysis["front_details"][0]["description"] == DETAIL_TYPES["print"]
    assert analysis["front_details"][0]["location"] == "位置未说明"
    # 裸字符串按 rhinestone 兜底，避免模型换格式就整条丢约束；
    # 但 dict 缺 type 时宁可不判（不猜测类型），避免把未知装饰塞进禁止列表。
    assert [d["type"] for d in analysis["back_only_details"]] == ["rhinestone"]
    assert analysis["back_only_details"][0]["description"] == "纯描述字符串"
    assert analysis["confidence"] == 0.82


# 同一细节同时出现在两个列表时以正面为准：用户已经看过正面图，
# 正面列表是“事实”，背面列表只是“可能存在”。
def test_normalize_front_wins_when_detail_repeated():
    analysis = _normalize(
        {
            "front_details": [
                {"type": "lace", "description": "杯面蕾丝", "location": "杯面"}
            ],
            "back_only_details": [
                {"type": "lace", "description": "杯面蕾丝", "location": "杯面"}
            ],
        }
    )
    assert analysis["has_front_decoration"] is True
    assert analysis["back_only_details"] == []


# 提示词分流①：只在背面出现的类型 → 整类禁止进正面。
def test_policy_forbids_back_only_type():
    policy = build_detail_policy(
        {
            "front_details": [{"type": "logo", "description": "logo", "location": "杯面"}],
            "back_only_details": [
                {"type": "rhinestone", "description": "白点内衬", "location": "领口内侧"}
            ],
            "has_front_decoration": False,
            "has_front_logo": True,
            "fallback": False,
        }
    )
    assert any("正面不要出现点状/烫钻装饰" in line for line in policy)
    assert any("保留正面品牌标识" in line for line in policy)
    assert not any("保留正面点状" in line for line in policy)


# 提示词分流②：前后同款（正面烫钻 + 领口内侧点状）不能整类禁止，
# 否则会把正面真装饰也删掉；要写成“只保留前片已有、后片同类不得出现”。
def test_policy_handles_same_type_on_both_sides():
    policy = build_detail_policy(
        {
            "front_details": [
                {"type": "rhinestone", "description": "杯面水钻花", "location": "杯面"}
            ],
            "back_only_details": [
                {"type": "rhinestone", "description": "领口内侧点状", "location": "领口内侧"}
            ],
            "has_front_decoration": True,
            "has_front_logo": False,
            "fallback": False,
        }
    )
    joined = "\n".join(policy)
    assert "正面只保留前片已有的点状/烫钻装饰" in joined
    assert "保留正面点状/烫钻装饰的图案、位置、数量" in joined
    assert "正面不要出现点状/烫钻装饰" not in joined


# 提示词分流③：正面蕾丝 → 必须出现“保留图案、位置、数量”。
def test_policy_preserves_front_decoration():
    policy = build_detail_policy(
        {
            "front_details": [
                {"type": "lace", "description": "花卉蕾丝", "location": "杯面"}
            ],
            "back_only_details": [],
            "has_front_decoration": True,
            "has_front_logo": False,
            "fallback": False,
        }
    )
    assert any("保留正面蕾丝的图案、位置、数量" in line for line in policy)
    assert DECORATION_TYPES == ("rhinestone", "print", "embroidery", "lace")


# 没有装饰也没有背面细节：提示“不要凭空添加”，避免模型自由发挥。
def test_policy_plain_product_adds_no_invention_hint():
    policy = build_detail_policy(
        {
            "front_details": [],
            "back_only_details": [],
            "has_front_decoration": False,
            "has_front_logo": False,
            "fallback": False,
        }
    )
    assert any("不要凭空添加" in line for line in policy)


# 识别失败必须降级而不是阻断：仍然返回 prompt，且明确“不做强约束、人工复核”。
def test_build_prompt_falls_back_without_blocking(monkeypatch):
    def boom(_image_url):
        raise RuntimeError("network down")

    monkeypatch.setattr(
        "app.services.visual_detail.analyze_details", boom
    )
    prompt = build_model_detail_prompt(
        {"image_url": "whatever.jpg"}, "浅灰影棚，全躯干"
    )

    assert prompt.startswith("浅灰影棚，全躯干")
    assert "细节约束" in prompt
    assert "不做正/背面强约束" in prompt
    assert "人工复核" in prompt


# 传入已识别结果时不再调用模型（批量生成场景复用，避免每张重复计费）。
def test_build_prompt_reuses_analysis(monkeypatch):
    def should_not_call(_image_url):
        raise AssertionError("提供了 analysis 时不应再调用模型")

    monkeypatch.setattr(
        "app.services.visual_detail.analyze_details", should_not_call
    )
    prompt = build_model_detail_prompt(
        {"image_url": "x.jpg"},
        "棚拍背景",
        analysis={
            "front_details": [],
            "back_only_details": [
                {"type": "rhinestone", "description": "白点", "location": "领口内侧"}
            ],
            "has_front_decoration": False,
            "has_front_logo": False,
            "confidence": 0.9,
            "model": "qwen3.7-plus",
            "fallback": False,
        },
    )

    assert "棚拍背景" in prompt
    assert "qwen3.7-plus" in prompt
    assert "置信度 0.90" in prompt
    assert "正面不要出现点状/烫钻装饰" in prompt


# product 只要求有 image_url：ORM 行与 dict 都要能吃，服务层不绑 schema。
def test_build_prompt_accepts_orm_like_object(monkeypatch):
    class Row:
        image_url = "stored.jpg"

    captured: dict[str, str] = {}

    def fake(image_url):
        captured["url"] = image_url
        return {
            "front_details": [],
            "back_only_details": [],
            "has_front_decoration": False,
            "has_front_logo": False,
            "confidence": 0.5,
            "model": "fake",
            "fallback": False,
        }

    monkeypatch.setattr("app.services.visual_detail.analyze_details", fake)
    build_model_detail_prompt(Row(), "场景")
    assert captured["url"] == "stored.jpg"


# fallback 结果本身也要能直接喂给 policy（前端/日志会原样存这份 JSON）。
def test_policy_accepts_fallback_result():
    policy = build_detail_policy(
        {"fallback": True, "fallback_reason": "DASHSCOPE_API_KEY 未配置"}
    )
    assert len(policy) == 1
    assert "不做正/背面强约束" in policy[0]
