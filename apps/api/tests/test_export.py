from __future__ import annotations

from io import BytesIO
from zipfile import ZipFile

from app.models import Generation, Product
from app.services.export import build_export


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
