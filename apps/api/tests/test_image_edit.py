"""全躯干 AI 模特图的纯函数测试：三档裁切、角度 prompt、按序生成与单张失败。

这些测试不连数据库、不调外网：只验证“生成后必须裁 3:4”这条硬约束，
以及三张固定角度是否按 正面→35°→65° 顺序调用，避免把原型结论悄悄改掉。
"""

from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from app.services import image_edit


def _encoded(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("crop_top", "expected_size"),
    [(150, (1040, 1386)), (170, (1024, 1366))],
)
def test_crop_model_image_removes_face_and_returns_three_by_four(
    crop_top: int, expected_size: tuple[int, int]
) -> None:
    """1152×1536 原图按 y0=150/170 只裁脸，得到两种全躯干尺寸。

    顶部涂红模拟“脸/下巴”，裁完顶边必须是蓝色肌肤区；双肩与下摆
    不在这条纯函数里验证，由集成测试的 3:4 尺寸和 prompt 约束共同保证。
    """
    image = Image.new("RGB", (1152, 1536), "blue")
    ImageDraw.Draw(image).rectangle((0, 0, 1152, crop_top - 1), fill="red")

    cropped = Image.open(
        BytesIO(image_edit.crop_model_image(_encoded(image), crop_top))
    )

    assert cropped.size == expected_size
    assert cropped.getpixel((cropped.width // 2, 0)) == (0, 0, 255)
    assert cropped.getpixel((cropped.width // 2, 100)) == (0, 0, 255)


def test_build_model_prompt_uses_angle_and_extra() -> None:
    """三个角度的姿态句不能串；额外要求要拼进去；不再出现旧“肩带出画”。"""
    front = image_edit.build_model_prompt(0)
    angle35 = image_edit.build_model_prompt(35)
    angle65 = image_edit.build_model_prompt(65, "暖光")

    assert "正面站立" in front
    assert "约 35 度侧身" in angle35
    assert "约 65 度侧身" in angle65
    assert "双肩" in front and "下摆完整可见" in front
    assert "肩膀和肩带从画面上方两侧自然出画" not in front
    assert "额外要求：暖光" in angle65


def test_generate_model_images_runs_three_shots_and_collects_one_failure(
    monkeypatch,
) -> None:
    """三张按固定顺序生成；第二张失败只记录 error，第三张仍要继续跑。"""
    calls: list[dict[str, object]] = []

    def fake_raw(image_bytes, prompt, *, size, negative_prompt=None, max_side=1024):
        calls.append(
            {
                "image_bytes": image_bytes,
                "prompt": prompt,
                "size": size,
                "negative_prompt": negative_prompt,
                "max_side": max_side,
            }
        )
        if len(calls) == 2:
            raise image_edit.ImageEditError("第二张超时")
        return _encoded(Image.new("RGB", (1152, 1536), "blue"))

    monkeypatch.setattr(image_edit, "_generate_raw", fake_raw)
    results = image_edit.generate_model_images(b"real-product", "暖光")

    assert [item.shot.key for item in results] == [
        "front",
        "angle35",
        "angle65",
    ]
    assert [item.data is not None for item in results] == [True, False, True]
    assert results[1].error == "第二张超时"

    expected_sizes = [(1040, 1386), None, (1024, 1366)]
    for item, expected in zip(results, expected_sizes, strict=True):
        if expected is None:
            assert item.data is None
        else:
            assert item.data is not None
            assert Image.open(BytesIO(item.data)).size == expected

    # 三张都必须走同一条固定参数：1152*1536、负向词、参考图 1280。
    assert len(calls) == 3
    assert all(call["size"] == "1152*1536" for call in calls)
    assert all("face" in str(call["negative_prompt"]) for call in calls)
    assert all(call["max_side"] == 1280 for call in calls)
    assert "暖光" in str(calls[0]["prompt"])
    assert "暖光" in str(calls[2]["prompt"])
    assert "约 65 度侧身" in str(calls[2]["prompt"])


def _analysis_with_back_rhinestone() -> dict:
    """模拟 74d：白点只在领口内侧/后片，正面没有装饰，只有 logo。"""
    return {
        "front_details": [
            {"type": "logo", "description": "胸前小标", "location": "鸡心"}
        ],
        "back_only_details": [
            {
                "type": "rhinestone",
                "description": "白色点状内衬",
                "location": "领口内侧后片",
            }
        ],
        "has_front_decoration": False,
        "has_front_logo": True,
        "confidence": 0.95,
        "evidence": "白点只在领口开口内侧，前片无同款装饰",
        "model": "qwen3.7-plus",
        "latency_ms": 4230,
        "usage": {},
        "fallback": False,
    }


def test_generate_model_images_injects_back_only_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """74d 的背面白点必须变成“正面不要出现点状”，不能变成“保留正面点状”。"""
    prompts: list[str] = []

    def fake_raw(image_bytes, prompt, *, size, negative_prompt=None, max_side=1024):
        prompts.append(prompt)
        return _encoded(Image.new("RGB", (1152, 1536), "blue"))

    monkeypatch.setattr(image_edit, "_generate_raw", fake_raw)
    image_edit.generate_model_images(
        b"real-product",
        "暖光",
        detail_analysis=_analysis_with_back_rhinestone(),
    )

    assert len(prompts) == 3
    for prompt in prompts:
        assert "细节约束（视觉识别：qwen3.7-plus，置信度 0.95）" in prompt
        assert "正面不要出现点状/烫钻装饰" in prompt
        assert "保留正面点状" not in prompt
        assert "保留正面品牌标识（logo）" in prompt


def test_generate_model_images_injects_front_decoration_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """构造正面小花：必须保留前片印花；前后同款时只保留前片那部分。"""
    prompts: list[str] = []

    def fake_raw(image_bytes, prompt, *, size, negative_prompt=None, max_side=1024):
        prompts.append(prompt)
        return _encoded(Image.new("RGB", (1152, 1536), "blue"))

    analysis = {
        "front_details": [
            {"type": "print", "description": "杯面小碎花", "location": "两个杯面"},
            {"type": "rhinestone", "description": "前片点钻", "location": "鸡心"},
        ],
        "back_only_details": [
            {"type": "rhinestone", "description": "后片点钻", "location": "后片"}
        ],
        "has_front_decoration": True,
        "has_front_logo": False,
        "confidence": 0.9,
        "fallback": False,
    }
    monkeypatch.setattr(image_edit, "_generate_raw", fake_raw)
    image_edit.generate_model_images(b"real-product", detail_analysis=analysis)

    assert len(prompts) == 3
    for prompt in prompts:
        assert "保留正面印花图案" in prompt
        assert "正面只保留前片已有的点状/烫钻装饰" in prompt
        assert "领口内侧/后片的同类点状/烫钻装饰不得出现在正面画面中" in prompt


def test_generate_model_images_falls_back_to_base_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """识别失败时退回旧 prompt：不加强约束、不阻断三张生成。"""
    prompts: list[str] = []

    def fake_raw(image_bytes, prompt, *, size, negative_prompt=None, max_side=1024):
        prompts.append(prompt)
        return _encoded(Image.new("RGB", (1152, 1536), "blue"))

    monkeypatch.setattr(image_edit, "_generate_raw", fake_raw)
    image_edit.generate_model_images(
        b"real-product",
        detail_analysis={
            "front_details": [],
            "back_only_details": [],
            "has_front_decoration": False,
            "has_front_logo": False,
            "confidence": 0.0,
            "fallback": True,
            "fallback_reason": "超时",
        },
    )

    assert len(prompts) == 3
    for shot, prompt in zip(image_edit.MODEL_SHOTS, prompts, strict=True):
        assert prompt == image_edit.build_model_prompt(shot.angle)
        assert "细节约束" not in prompt
