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


def test_women_panty_uses_lower_body_shots_and_prompt() -> None:
    """女裤模特图：三张腰胯/大腿构图，prompt 明确不要头颈肩。

    为什么单独断言：文胸 prompt 的“双肩/肩带/领口/下摆”如果漏进女裤，
    模型会把裤装拍成上装，或为了露肩带而带上脖子/下巴。
    """
    shots = image_edit.model_shots_for("women_panty")
    assert [shot.key for shot in shots] == ["front", "angle35", "angle65"]
    assert [shot.label for shot in shots] == ["正面腰胯", "侧身约 35°", "侧身约 65°"]
    assert all(shot.crop_top == 0 for shot in shots)

    prompt = image_edit.build_model_prompt(0, garment_type="women_panty")
    assert "腰胯" in prompt and "大腿中部" in prompt
    assert "腰头" in prompt and "裆部" in prompt and "侧缝" in prompt
    assert "不要出现头部" in prompt and "脖子" in prompt
    assert "肩带" not in prompt and "领口" not in prompt
    assert "别出现脸" not in prompt


def test_structure_prompt_only_appended_for_risky_pattern() -> None:
    """高腰/侧拼款才追加结构条款：腰头高度、侧拼片、裆布、蕾丝前片。

    为什么单独测：结构条款是 t47 原型里唯一能把 4734 腰头“拉回一半”的手段，
    但它同时会把普通低腰款也拍成高腰，所以默认必须关闭，只有路由判定风险后才开。
    """
    plain = image_edit.build_model_prompt(0, garment_type="women_panty")
    risky = image_edit.build_model_prompt(
        0, garment_type="women_panty", structure=True
    )

    assert image_edit.LOWER_STRUCTURE_PROMPT not in plain
    assert "自然腰线" in risky and "侧片" in risky and "裆布" in risky
    assert "蕾丝前片" in risky
    # 文胸不走下半身 prompt，structure 不能把结构条款串到文胸里
    assert image_edit.LOWER_STRUCTURE_PROMPT not in image_edit.build_model_prompt(
        0, structure=True
    )


def test_structure_switch_also_swaps_negative_prompt() -> None:
    """高风险款除了正向条款，负向词还要压 low rise / 缺侧片，双保险。"""
    seen: list[str] = []

    def fake_raw(_source, _prompt, *, size, negative_prompt, max_side):
        seen.append(negative_prompt or "")
        return _png_bytes()

    original = image_edit._generate_raw
    image_edit._generate_raw = fake_raw
    try:
        image_edit.generate_model_images(
            _png_bytes(), garment_type="women_panty", structure=True
        )
        image_edit.generate_model_images(_png_bytes(), garment_type="women_panty")
    finally:
        image_edit._generate_raw = original

    assert "low rise" in seen[0].lower() and "side panel" in seen[0].lower()
    assert "low rise" not in seen[3].lower()


def _png_bytes() -> bytes:
    return _encoded(Image.new("RGB", (1152, 1536), "white"))


def test_men_panty_prompt_reserves_male_model_wording() -> None:
    """男裤复用下半身配方，但模特称谓切男模；本轮不要求跑通。"""
    prompt = image_edit.build_model_prompt(35, garment_type="men_panty")
    assert "男模" in prompt
    assert "腰胯" in prompt and "大腿中部" in prompt


def test_compose_model_image_returns_three_by_four_png() -> None:
    """纯 Pillow 合成：黑底商品贴到灰底模特图，仍输出 3:4 PNG。

    用几何图形而不是真实照片，避免测试依赖 evidence 文件；真实 4733/4734
    的观感结论在 docs/女裤-商品保真合成接入.md 中记录。
    """
    source = Image.new("RGB", (1200, 1200), "white")
    ImageDraw.Draw(source).rectangle((250, 300, 950, 900), fill=(20, 20, 20))
    base = Image.new("RGB", (768, 1024), (210, 210, 210))
    ImageDraw.Draw(base).polygon(
        [(230, 330), (538, 330), (560, 760), (208, 760)], fill=(20, 20, 20)
    )

    data = image_edit.compose_model_image(_encoded(source), _encoded(base))

    assert data.startswith(b"\x89PNG")
    with Image.open(BytesIO(data)) as output:
        assert output.size == (768, 1024)


def test_main_row_band_drops_thin_top_and_bottom_tails() -> None:
    """窄的顶部挂绳/底部阴影行不能进入主行带，否则会被拉成翅膀/垂片。"""
    rows = {y: (100, 400) for y in range(50, 150)}
    rows[0] = (290, 310)   # 顶部细挂绳
    rows[200] = (290, 310)  # 底部细阴影

    band = image_edit._main_row_band(rows, ratio=0.2)

    assert min(band) == 50 and max(band) == 149
    assert all(left == 100 and right == 400 for left, right in band.values())


def test_rows_of_main_run_ignores_detached_side_string() -> None:
    """底图腰侧挂绳是独立窄 run，不能算进腰头左右端点。"""
    mask = Image.new("L", (200, 200), 0)
    draw = ImageDraw.Draw(mask)
    draw.rectangle((40, 50, 160, 150), fill=255)
    draw.rectangle((5, 50, 8, 150), fill=255)  # 左侧独立细挂绳

    rows = image_edit._rows_of_main_run(mask, (0, 0, 200, 200))

    assert rows
    assert all(left >= 35 for left, _right in rows.values())


def test_target_mask_ignores_warm_skin_shadow_beside_dark_product() -> None:
    """深色商品旁的暖色皮肤阴影不能进 mask，否则腰头会被拉出“小翅膀”。

    这是 4733 回归：黑色蕾丝 R≈G≈B，手臂/腰侧阴影 R 明显大于 B；
    mask 若把阴影当商品，合成后会在腰侧多出一块横向蕾丝角。
    """
    base = Image.new("RGB", (200, 300), (235, 235, 235))
    draw = ImageDraw.Draw(base)
    # 商品主体：中性深灰，模拟 4733 黑蕾丝。
    draw.rectangle((70, 110, 139, 199), fill=(55, 55, 65))
    # 紧贴商品左侧的暖色阴影/手臂：颜色距离够近，但 R-B=40，必须排除。
    draw.rectangle((40, 120, 69, 199), fill=(95, 70, 55))

    mask, box = image_edit._target_region(base, (57, 55, 67))

    assert box[0] >= 68, f"mask 左边界被暖色阴影带偏: {box}"
    assert mask.getpixel((50, 150)) == 0
