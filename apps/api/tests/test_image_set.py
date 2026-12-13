"""中文导读
--------
套图生成的输出契约：5 段顺序固定、内容是合法 PNG。fixture 为内存 Product/Generation。
"""

from app.models import Generation, Product
from app.services.image_set import build_image_set


# 保护套图生成契约：固定 5 段（主图/卖点/材质/尺码/场景）且顺序稳定，
# 输出是真 PNG（magic 校验）。为什么：前端按段位渲染、ZIP 按文件名归档。
def test_build_image_set_contains_five_sections() -> None:
    product = Product(
        id="p-image-set",
        sku="PN-SET-001",
        title="无钢圈运动文胸",
        image_url=None,
        attributes={
            "items": {
                "craft": {"value": "无钢圈"},
                "lace": {"value": "光面"},
            }
        },
    )
    generation = Generation(
        id="g-image-set",
        product_id=product.id,
        platform="tiktok",
        language="zh",
        variant="stable",
        content={
            "title": "无钢圈运动文胸 透气舒适",
            "bullets": ["无钢圈不勒", "透气不闷", "固定肩带"],
            "description": "适合日常通勤和轻运动。",
            "fabric": "锦纶 82% / 氨纶 18%",
            "care": "冷水手洗，不可漂白",
            "size_chart": [
                {"size": "M", "underbust": "73-77", "bust": "83-87"}
            ],
        },
    )
    images = build_image_set(generation, product)
    assert [kind for kind, _ in images] == [
        "main",
        "selling",
        "material",
        "size",
        "scene",
    ]
    assert all(data.startswith(b"\x89PNG") for _, data in images)
