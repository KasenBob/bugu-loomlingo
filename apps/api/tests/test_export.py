"""中文导读
--------
素材导出 ZIP 的内容契约：核心文件齐全、导出用修正后文案、详情页 PNG 非空、
空套图也有 manifest。fixture 是内存里的 Product/Generation（含图片 URL 与 content）。
"""

from __future__ import annotations

import json
from io import BytesIO
from zipfile import ZipFile

from app.models import Generation, Product
from app.services.export import build_export


# 保护导出包的内容清单：listing.md/txt、尺码表 CSV、属性 JSON、合规报告、manifest、README，
# 且 listing 里要有标题和 SKU。这是交付给运营的“可直接上架素材包”契约。
def test_export_zip_contains_core_files() -> None:
    product = Product(
        id="p-test",
        sku="PN-TEST-001",
        title="测试样衣",
        image_url=None,
        attributes={"items": {"category": {"value": "文胸", "confidence": 0.98}}},
    )
    generation = Generation(
        id="g-test",
        product_id=product.id,
        platform="tiktok",
        language="en",
        variant="stable",
        content={
            "title": "Seamless Support Bra",
            "bullets": ["No underwire", "Invisible under clothes"],
            "description": "A comfortable bra.",
            "keywords": ["seamless bra", "no underwire bra"],
            "size_chart": [{"size": "M", "underbust": "73–77", "bust": "83–87"}],
            "fabric": "Nylon 82% / Spandex 18%",
            "care": "Hand wash cold",
            "sources": [],
            "model": "test",
            "mock": True,
        },
    )

    data, filename = build_export(generation, product)

    assert filename.endswith(".zip")
    with ZipFile(BytesIO(data)) as archive:
        names = set(archive.namelist())
        assert {
            "listing.md",
            "listing.txt",
            "size_chart.csv",
            "attributes.json",
            "compliance_report.json",
            "manifest.json",
            "README.txt",
        } <= names
        listing = archive.read("listing.md").decode("utf-8")
        assert "Seamless Support Bra" in listing
        assert "PN-TEST-001" in listing


# 保护导出用“修正后文案”：改完内容再导，报告里必须是 100 分、export_allowed=True，
# 不能还带着旧文案的 94 分。
def test_export_reflects_corrected_content() -> None:
    product = Product(
        id="p-fixed",
        sku="PN-FIXED-001",
        title="修正后的样衣",
        image_url=None,
        attributes={},
    )
    generation = Generation(
        id="g-fixed",
        product_id=product.id,
        platform="tiktok",
        language="en",
        variant="stable",
        content={
            "title": "Seamless Support Bra",
            "bullets": ["Jelly-strip support holds without a painful underwire."],
            "description": (
                "A smooth, supportive fit. Size note: measure your underbust. "
                "Made in Puning, Guangdong, China."
            ),
            "keywords": ["seamless bra"],
            "size_chart": [{"size": "M", "underbust": "73–77", "bust": "83–87"}],
            "fabric": "Nylon 82% / Spandex 18%",
            "care": "Hand wash cold",
            "sources": [],
            "model": "test",
            "mock": True,
        },
    )

    data, _ = build_export(generation, product)
    with ZipFile(BytesIO(data)) as archive:
        report = json.loads(archive.read("compliance_report.json"))
    assert report["score"] == 100
    assert report["export_allowed"] is True


# 保护详情页长图确实被渲染进 ZIP（PNG、体积 >10KB 说明不是空白占位）。
def test_export_contains_detail_page_png() -> None:
    product = Product(
        id="p-detail",
        sku="PN-DETAIL-001",
        title="详情页测试样衣",
        image_url=None,
        attributes={"items": {"craft": {"value": "无钢圈", "confidence": 0.9}}},
    )
    generation = Generation(
        id="g-detail",
        product_id=product.id,
        platform="tiktok",
        language="zh",
        variant="stable",
        content={
            "title": "无钢圈运动文胸 透气固定肩带",
            "bullets": ["无钢圈结构，减少压迫感。", "固定肩带，日常通勤不滑落。", "透气面料，适合久穿。"],
            "description": "无钢圈运动文胸，适合日常通勤和轻运动。",
            "keywords": ["无钢圈文胸"],
            "size_chart": [{"size": "M", "underbust": "73–77", "bust": "83–87"}],
            "fabric": "锦纶 82% / 氨纶 18%",
            "care": "手洗冷水，不可漂白，阴凉处晾干。",
            "sources": [],
            "model": "test",
            "mock": True,
        },
    )

    data, _ = build_export(generation, product)
    with ZipFile(BytesIO(data)) as archive:
        names = set(archive.namelist())
        assert "images/detail-page.png" in names
        png = archive.read("images/detail-page.png")
        assert png.startswith(b"\x89PNG")
        assert len(png) > 10_000


# 保护空套图也能导出：没有套图时仍要有 README.txt + manifest.json，
# 避免运营拿到一个“打不开/缺说明”的 ZIP。
def test_image_set_export_contains_manifest() -> None:
    from app.services.export import build_image_set_export

    product = Product(
        id="p-set",
        sku="PN-SET-001",
        title="套图测试",
        image_url=None,
        attributes={},
    )
    data, filename = build_image_set_export(product, [])
    assert filename.endswith(".zip")
    with ZipFile(BytesIO(data)) as archive:
        names = set(archive.namelist())
        assert {"README.txt", "manifest.json"} <= names
