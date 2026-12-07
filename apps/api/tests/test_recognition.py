from app.services.recognition import (
    FIELD_KEYS,
    _mock_result,
    _normalize_items,
    _parse_json,
)


def test_parse_json_accepts_fenced_output():
    payload = _parse_json(
        """```json
        {"category": {"value": "文胸", "confidence": 0.9, "evidence": "轮廓"}}
        ```"""
    )
    assert payload["category"]["value"] == "文胸"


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


def test_mock_result_keeps_eight_attributes():
    result = _mock_result("/media/demo.png")
    assert result["mock"] is True
    assert result["model"] == "mock-v0"
    assert len(result["items"]) == 8
    assert result["overall_confidence"] > 0
