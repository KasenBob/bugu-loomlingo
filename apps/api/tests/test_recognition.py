"""中文导读
--------
识别链路纯函数与门禁：模型输出解析（容忍 markdown 围栏）、属性归一化（补齐/夹取/过滤）、
演示 mock 结果、本地 /media/normalized 路径解析、qwen 失败不回落 mock。不建库。
"""

import base64
import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from app.services import media, recognition
from app.services.recognition import (
    FIELD_KEYS,
    RecognitionError,
    _image_to_data_url,
    _mock_result,
    _normalize_items,
    _parse_json,
    recognize,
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


# P0-1：上传返回 /media/normalized/<uuid>.jpg，识别必须按 /media/ 完整路径解析，
# 不能只取 basename 去 storage 根目录找；这里同时断言像素确实来自磁盘文件。
def test_image_to_data_url_resolves_normalized_media_path(tmp_path, monkeypatch):
    folder = tmp_path / "normalized"
    folder.mkdir()
    source = folder / "norm.jpg"
    Image.new("RGB", (32, 32), (16, 32, 64)).save(source, format="JPEG", quality=95)
    monkeypatch.setattr(
        media, "get_settings", lambda: SimpleNamespace(storage_dir=str(tmp_path))
    )

    data_url = _image_to_data_url("/media/normalized/norm.jpg")

    assert data_url.startswith("data:image/jpeg;base64,")
    decoded = Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGB")
    pixel = decoded.getpixel((16, 16))
    assert all(abs(pixel[i] - expected) <= 8 for i, expected in enumerate((16, 32, 64)))


# qwen 模式下模型失败必须抛错给路由转 502，禁止静默返回 mock 的 200。
def test_recognize_qwen_failure_raises_instead_of_mock(monkeypatch):
    class Settings:
        vision_mode = "qwen"
        dashscope_api_key = "test-key"
        qwen_vl_base_url = "https://example.invalid"
        qwen_vl_model = "qwen3-vl-plus"
        vision_timeout_seconds = 1

    monkeypatch.setattr(recognition, "get_settings", lambda: Settings())
    monkeypatch.setattr(
        recognition, "recognize_with_qwen", lambda *_: (_ for _ in ()).throw(RecognitionError("model down"))
    )

    with pytest.raises(RecognitionError, match="model down"):
        recognize("/media/normalized/missing.jpg")


# 只有显式 mock 模式才允许返回演示数据，并保留 mock=true。
def test_recognize_mock_mode_is_explicit(monkeypatch):
    class Settings:
        vision_mode = "mock"

    monkeypatch.setattr(recognition, "get_settings", lambda: Settings())
    result = recognize("/media/normalized/whatever.jpg", "women_panty")
    assert result["mock"] is True
    assert result["model"] == "mock-v0"
