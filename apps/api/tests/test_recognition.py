"""中文导读
--------
识别链路的三段纯函数：模型输出解析（容忍 markdown 围栏）、属性归一化（补齐/夹取/过滤）、
Mock 兜底（无 Key 时仍给 8 属性）。不访问网络、不建库。
"""

from app.services.recognition import (
    FIELD_KEYS,
    _mock_result,
    _normalize_items,
    _parse_json,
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


# 保护 Mock 识别兜底：无 Key 时也返回 8 属性、model=mock-v0、整体置信度>0，
# 保证 demo 与 CI 不依赖外部 API。
def test_mock_result_keeps_eight_attributes():
    result = _mock_result("/media/demo.png")
    assert result["mock"] is True
    assert result["model"] == "mock-v0"
    assert len(result["items"]) == 8
    assert result["overall_confidence"] > 0
