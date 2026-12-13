"""中文导读
--------
识别链路的三段纯函数：模型输出解析（容忍 markdown 围栏）、属性归一化（补齐/夹取/过滤）、
Mock 兜底（无 Key 时仍给 8 属性）。不访问网络、不建库。
"""

import json

from app.services import recognition
from app.services.recognition import (
    FIELD_KEYS,
    _mock_result,
    _normalize_items,
    _parse_json,
    recognize_with_qwen,
)


# 保护模型输出解析：```json 围栏/前后废话都要能取出 JSON。
# 为什么：Qwen 经常带 markdown 围栏，解析失败会被误判成“识别失败”。
def test_parse_json_accepts_fenced_output():
    payload = _parse_json(
        """```json
        {"category": {"value": "文胸", "confidence": 0.9, "evidence": "轮廓"}}
        ```"""
    )
    assert payload["category"]["value"] == "文胸"


# 保护属性归一化：补齐 8 个字段、置信度夹到 [0,1]、非法值归“其他”、
# 卖点最多 4 个、evidence 不能为空。前端与合规都假定“8 属性齐全”。
def test_normalize_items_fills_all_fields_and_filters_values():
    items = _normalize_items(
        {
            "items": {
                "category": {"value": "文胸", "confidence": 2, "evidence": "轮廓"},
                "cup": {"value": "不存在", "confidence": -1},
                "selling_points": {
                    "value": ["聚拢", "乱写", "透气", "舒适", "防滑", "无痕"],
                    "confidence": 0.8,
                },
            }
        }
    )

    assert set(items) == set(FIELD_KEYS)
    assert items["category"]["confidence"] == 1.0
    assert items["cup"]["value"] == "其他"
    assert items["cup"]["confidence"] == 0.0
    assert items["selling_points"]["value"] == ["聚拢", "透气", "舒适", "防滑"]
    assert all(item["evidence"] for item in items.values())


def test_qwen_women_prompt_is_not_bra_prompt(monkeypatch):
    """真实识别必须把 garment_type 传给 prompt，否则女裤会被当文胸抽字段。"""
    class Settings:
        dashscope_api_key = "test-key"
        qwen_vl_base_url = "https://example.invalid"
        qwen_vl_model = "qwen3-vl-plus"
        vision_timeout_seconds = 3

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [
                    {"message": {"content": json.dumps({"items": {}}, ensure_ascii=False)}}
                ]
            }

    captured = {}

    def fake_post(url, headers, json, timeout):
        captured["body"] = json
        return Response()

    monkeypatch.setattr(recognition, "get_settings", lambda: Settings())
    monkeypatch.setattr(recognition, "_image_to_data_url", lambda _: "data:image/png;base64,AA")
    monkeypatch.setattr(recognition.httpx, "post", fake_post)
    recognize_with_qwen("dummy.png", "women_panty")
    prompt = captured["body"]["messages"][1]["content"][1]["text"]
    assert "丁字裤" in prompt
    assert "waist_type" in prompt


# 保护 Mock 识别兜底：无 Key 时也返回 8 属性、model=mock-v0、整体置信度>0，
# 保证 demo 与 CI 不依赖外部 API。
def test_mock_result_keeps_eight_attributes():
    result = _mock_result("/media/demo.png")
    assert result["mock"] is True
    assert result["model"] == "mock-v0"
    assert len(result["items"]) == 8
    assert result["overall_confidence"] > 0
