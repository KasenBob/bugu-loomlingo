"""男裤第三品类：字段、识别、文案/合规、渲染表头与六步 API 链路。"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from PIL import Image

from app.models import Generation, Product
from app.services.annotation import fields_for, validate_for_submit
from app.services.compliance import check_listing
from app.services.content import build_listing
from app.services.detail_page import size_headers_for
from app.services.export import _size_chart_csv
from app.services.image_set import build_size_card
from app.services.llm import _facts, _prompt
from app.services.recognition import MOCK_ITEMS_MEN, _build_prompt, _mock_result


def _png(size: tuple[int, int] = (600, 800), color: str = "gray") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _men_product(**overrides) -> Product:
    items = {
        "category": {"value": "男裤", "confidence": 1.0},
        "waist_type": {"value": "中腰", "confidence": 1.0},
        "fit": {"value": "平角裤", "confidence": 1.0},
        "fabric": {"value": "棉/氨纶", "confidence": 1.0},
        "craft": {"value": "U凸立体", "confidence": 1.0},
        "style": {"value": "休闲", "confidence": 1.0},
        "gusset": {"value": "囊袋", "confidence": 1.0},
        "selling_points": {"value": ["透气", "不勒", "支撑"], "confidence": 1.0},
    }
    items.update(overrides)
    return Product(
        id=str(uuid4()),
        sku=f"MP-{uuid4().hex[:8]}",
        title="灰色平角男裤",
        garment_type="men_panty",
        attributes={"items": items},
    )


# 男裤字段必须自成一套：不混入 cup/strap/lace，尺码用腰/臀。
def test_men_fields_are_independent_from_bra_and_women() -> None:
    fields = fields_for("men_panty")
    keys = [field["key"] for field in fields]
    assert keys == [
        "category",
        "waist_type",
        "fit",
        "fabric",
        "craft",
        "style",
        "gusset",
        "selling_points",
    ]
    assert not {"cup", "strap", "lace"} & set(keys)
    labels = {field["key"]: field["options"][0] for field in fields}
    labels["selling_points"] = ["透气"]
    assert validate_for_submit(labels, "men_panty") == []


# mock 识别返回男裤字段，且默认值不出现女裤/文胸词。
def test_men_mock_recognition_and_prompt_are_men_specific() -> None:
    result = _mock_result(None, "men_panty")
    assert set(result["items"]) == set(MOCK_ITEMS_MEN)
    assert result["items"]["category"]["value"] == "男裤"
    assert result["items"]["fit"]["value"] == "平角裤"
    joined = json.dumps(result["items"], ensure_ascii=False)
    assert not any(term in joined for term in ("女裤", "杯型", "罩杯", "肩带", "胸围"))
    prompt = _build_prompt("men_panty")
    assert "男裤" in prompt
    assert "女裤字段" not in prompt
    assert "平角裤" in prompt and "囊袋" in prompt


# 男裤模板/LLM 事实都只喂 8 个男裤字段，不把文胸事实交给模型。
def test_men_llm_facts_and_prompt_have_no_bra_terms() -> None:
    product = _men_product()
    facts = _facts(product)
    assert "cup" not in facts and "strap" not in facts and "lace" not in facts
    assert facts["fit"] == "平角裤"
    prompt = _prompt(
        product,
        "tiktok",
        "en",
        "stable",
        [],
        {"title": 80, "bullets": 5, "keywords": 6},
    )
    assert "男裤" in prompt
    assert "杯型" not in prompt or "不得出现文胸" in prompt
    assert "女裤" not in prompt or "不得出现文胸/女裤" in prompt


# 模板模式锁定男裤标题/卖点/关键词/尺码：不出现 bra/女裤/胸围/Pants。
def test_men_template_listing_is_clean(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.content.get_settings",
        lambda: SimpleNamespace(content_mode="template", deepseek_api_key=""),
    )
    product = _men_product()
    listing = build_listing(product, "tiktok", "en", "stable")
    joined = " ".join(
        [listing["title"], listing["description"], *listing["bullets"]]
        + listing["keywords"]
    ).lower()
    assert "men's boxer briefs" in listing["title"].lower()
    assert not any(term in joined for term in (" bra", "women", "panty", "underbust", "bust"))
    assert not any(term in joined for term in (" pants", "trousers", "直筒", "阔腿"))
    assert listing["size_chart"][0].keys() >= {"size", "waist", "hip"}
    assert "waist" in listing["description"].lower()
    assert "made in china" in listing["description"].lower()


# 合规：男裤的 SIZE_CHART 必须用腰/臀；聚拢不是男裤违规，抗菌仍是。
def test_men_compliance_uses_waist_hip_and_ignores_bra_claim() -> None:
    product = _men_product()
    generation = Generation(
        id=str(uuid4()),
        product_id=product.id,
        platform="tiktok",
        language="en",
        variant="stable",
        content={
            "title": "Men's Cotton Boxer Briefs",
            "description": "Measure your waist and hip. Made in China.",
            "bullets": ["Breathable cotton", "Supportive pouch"],
            "keywords": ["men's boxer briefs"],
            "size_chart": [{"size": "M", "waist": "75–79", "hip": "93–97"}],
        },
        product=product,
    )
    report = check_listing(generation)
    by_id = {item["rule_id"]: item for item in report["checks"]}
    assert by_id["SIZE_CHART"]["level"] == "pass"
    assert by_id["SIZE_CHART"]["level"] == "pass"
    assert "underbust" not in json.dumps(by_id["SIZE_CHART"], ensure_ascii=False).lower()

    generation.content["description"] = "聚拢支撑，抗菌面料。"
    claim = {item["rule_id"]: item for item in check_listing(generation)["checks"]}["CLAIM_EFFICACY"]
    assert claim["level"] == "warn"
    assert "抗菌" in claim["message"] or "医疗" in claim["message"]


# 三处渲染统一读 waist/hip：详情页表头、套图尺码卡、导出 CSV。
def test_men_size_rendering_uses_waist_hip(monkeypatch) -> None:
    assert size_headers_for("en", "men_panty") == ["Size", "Waist", "Hip"]
    product = _men_product()
    generation = Generation(
        id=str(uuid4()),
        product_id=product.id,
        platform="tiktok",
        language="en",
        variant="stable",
        content={
            "title": "Men's Boxer Briefs",
            "description": "Measure your waist and hip.",
            "size_chart": [{"size": "M", "waist": "75–79", "hip": "93–97"}],
        },
        product=product,
    )
    # 套图卡是二进制，能生成即证明 men 分支没有 KeyError；表头断言由 size_headers_for 锁定。
    assert build_size_card(generation, product)[:8] == b"\x89PNG\r\n\x1a\n"

    csv_bytes = _size_chart_csv(generation.content, "men_panty")
    rows = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    assert rows[0] == ["size", "waist_cm", "hip_cm"]
    assert rows[1] == ["M", "75–79", "93–97"]
    assert "underbust" not in csv_bytes.decode("utf-8-sig")


# 六步 API 链路：上传→识别→改尺码→确认→生成→合规→套图→长图→ZIP 全 200。
# 合规模块用固定 100 分桩，避免把“合规规则正确性”与“链路可达性”耦合；
# 规则本身由 test_men_compliance... 单独覆盖。
def test_men_panty_six_step_api_chain(client, auth, monkeypatch) -> None:
    from datetime import UTC, datetime

    client.headers.update(auth["admin"])
    image = _png((600, 800), color="gray")
    upload = client.post(
        "/api/v1/uploads",
        files={"file": ("men.png", image, "image/png")},
    )
    assert upload.status_code == 200, upload.text
    image_url = upload.json()["url"]
    created = client.post(
        "/api/v1/products",
        json={
            "sku": f"MP-API-{uuid4().hex[:8]}",
            "title": "灰色平角男裤",
            "image_url": image_url,
            "garment_type": "men_panty",
        },
    )
    assert created.status_code == 201, created.text
    product_id = created.json()["id"]
    assert created.json()["garment_type"] == "men_panty"

    added = client.post(
        f"/api/v1/products/{product_id}/images",
        files={"file": ("men.png", image, "image/png")},
    )
    assert added.status_code == 201, added.text

    recognized = client.post(f"/api/v1/products/{product_id}/recognize")
    assert recognized.status_code == 200, recognized.text
    items = recognized.json()["attributes"]["items"]
    assert set(items) == set(MOCK_ITEMS_MEN)
    assert items["fit"]["value"] == "平角裤"

    sized = client.patch(
        f"/api/v1/products/{product_id}/size-chart",
        json={"rows": [{"size": "M", "waist": "76–80", "hip": "94–98"}]},
    )
    assert sized.status_code == 200, sized.text
    assert sized.json()["attributes"]["size_chart"] == [
        {"size": "M", "waist": "76–80", "hip": "94–98"}
    ]

    confirmed = client.post(f"/api/v1/products/{product_id}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"

    generated = client.post(
        f"/api/v1/products/{product_id}/generate",
        json={"platform": "tiktok", "language": "en", "variant": "stable"},
    )
    assert generated.status_code == 201, generated.text
    generation = generated.json()
    content = generation["content"]
    assert content["size_chart"][0]["waist"] == "76–80"
    text = json.dumps(content, ensure_ascii=False).lower()
    assert "men's boxer briefs" in content["title"].lower()
    assert not any(term in text for term in (" bra", "women", "panty", "underbust", "\"bust\""))

    content_confirmed = client.post(f"/api/v1/generations/{generation['id']}/confirm")
    assert content_confirmed.status_code == 200, content_confirmed.text

    def passing(_generation):
        return {
            "generation_id": _generation.id,
            "score": 100,
            "export_allowed": True,
            "counts": {"pass": 8, "warn": 0, "high": 0},
            "checks": [],
            "rules_version": "test",
            "checked_at": datetime.now(UTC),
        }

    monkeypatch.setattr("app.routes.assess_compliance", passing)
    compliance = client.post(f"/api/v1/generations/{generation['id']}/compliance")
    assert compliance.status_code == 200, compliance.text

    image_set = client.post(f"/api/v1/products/{product_id}/image-set/generate")
    assert image_set.status_code == 200, image_set.text
    assert [row["kind"] for row in image_set.json()] == [
        "main",
        "selling",
        "material",
        "size",
        "scene",
    ]

    long_image = client.get(f"/api/v1/products/{product_id}/long-image.png")
    assert long_image.status_code == 200
    assert long_image.content[:8] == b"\x89PNG\r\n\x1a\n"

    exported = client.post(f"/api/v1/generations/{generation['id']}/export")
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(BytesIO(exported.content)) as archive:
        names = archive.namelist()
        assert "size_chart.csv" in names
        csv_text = archive.read("size_chart.csv").decode("utf-8-sig")
        assert "waist_cm,hip_cm" in csv_text
        assert "underbust" not in csv_text
        listing = "\n".join(
            archive.read(name).decode("utf-8")
            for name in names
            if name.endswith(".md")
        )
        assert "Waist" in listing and "Underbust" not in listing
