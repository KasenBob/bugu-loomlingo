"""女裤品类回归：字段、尺码、文案、合规、模板表头。

中文导读
--------
这些用例只保护“女裤分支”与“文胸不受影响”两条线：
- 文胸仍是默认值，老请求不传 garment_type 时行为不变；
- 女裤用 independent 的 8 字段/尺码列/文案模板，不能混入 cup/strap/lace；
- 合规对女裤只保留医疗/抗菌等硬违规，不把“聚拢”等文胸词误判成功效。
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from PIL import Image

from app.models import Generation, Product
from app.services.annotation import (
    ANNOTATION_FIELDS,
    OPTIONAL_ANNOTATION_FIELDS,
    WOMEN_PANTY_FIELDS,
    contains_bra_terms,
)
from app.services.compliance import check_listing
from app.services.content import (
    DEFAULT_WOMEN_SIZE_CHART,
    SOURCES_WOMEN,
    build_listing,
)
from app.services.detail_page import _localized, size_headers_for
from app.services.export import _size_chart_csv
from app.services.recognition import recognize


def _women_items() -> dict[str, dict[str, object]]:
    values = {
        "category": "女裤",
        "waist_type": "高腰",
        "fit": "直筒",
        "fabric": "西装面料",
        "craft": "压线",
        "style": "通勤",
        "gusset": "纯棉裆",
        "selling_points": ["不勒", "透气", "垂感", "舒适"],
    }
    return {
        key: {"value": value, "confidence": 0.94, "evidence": "测试"}
        for key, value in values.items()
    }


def _women_product() -> Product:
    return Product(
        id=f"p-{uuid4().hex[:8]}",
        sku="WP-001",
        title="高腰直筒女裤",
        image_url=None,
        garment_type="women_panty",
        attributes={
            "items": _women_items(),
            "size_chart": [
                {"size": "M", "waist": "66-70", "hip": "90-94"},
                {"size": "L", "waist": "70-74", "hip": "94-98"},
            ],
        },
    )


def _women_generation(product: Product, content: dict) -> Generation:
    return Generation(
        id=f"g-{uuid4().hex[:8]}",
        product_id=product.id,
        platform="tiktok",
        language="en",
        variant="stable",
        content=content,
        product=product,
    )


def _upload_png() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (16, 16), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def test_women_panty_has_independent_fields() -> None:
    """女裤字段不能复用文胸：8 个 key 不同，且不含 cup/strap/lace。"""
    women_keys = [field["key"] for field in WOMEN_PANTY_FIELDS]
    bra_keys = [field["key"] for field in ANNOTATION_FIELDS]
    assert women_keys == [
        "category",
        "waist_type",
        "fit",
        "fabric",
        "craft",
        "style",
        "gusset",
        "selling_points",
    ]
    assert "gusset" in women_keys
    assert not ({"cup", "strap", "lace"} & set(women_keys))
    assert women_keys != bra_keys


def test_recognition_mock_returns_women_fields_without_bra_terms() -> None:
    """mock 识别也要按品类出字段，避免测试环境把女裤识别成文胸。"""
    result = recognize("dummy.png", "women_panty")
    items = result["items"]
    assert set(items) == {field["key"] for field in WOMEN_PANTY_FIELDS}
    assert not ({"cup", "strap", "lace"} & set(items))
    assert items["category"]["value"] == "女裤"
    assert not contains_bra_terms(str(items["gusset"]["value"]))


def test_women_listing_uses_pants_terms_and_waist_hip_size_chart() -> None:
    """女裤模板文案不得出现文胸词，尺码表只保留 size/waist/hip。"""
    product = _women_product()
    listing = build_listing(product, "tiktok", "en", "stable")
    joined = " ".join(
        [listing["title"], listing["description"], *listing["bullets"], *listing["keywords"]]
    )
    assert not contains_bra_terms(joined)
    assert all(
        set(row) == {"size", "waist", "hip"} for row in listing["size_chart"]
    )
    assert "waist" in joined.lower() or "high-waist" in joined.lower()
    # 女裤是内裤品类，英文标题/描述不能写成外裤 Pants/Trousers。
    assert "pants" not in joined.lower()
    assert "trousers" not in joined.lower()


@pytest.mark.parametrize(
    ("waist", "expected"),
    [
        ("中腰", {"zh": "中腰", "en": "mid waist", "id": "pinggang sedang", "th": "เอวกลาง"}),
        ("低腰", {"zh": "低腰", "en": "low waist", "id": "pinggang rendah", "th": "เอวต่ำ"}),
    ],
)
def test_women_template_waist_follows_waist_type(waist: str, expected: dict) -> None:
    """P1：中腰/低腰款模板不得再写死高腰（标题/描述/卖点/关键词四种语言一致）。"""
    product = _women_product()
    product.attributes["items"]["waist_type"]["value"] = waist
    for language in ("zh", "en", "id", "th"):
        for variant in ("stable", "social", "promo"):
            listing = build_listing(product, "tiktok", language, variant)
            blob = " ".join(
                [
                    listing["title"],
                    listing["description"],
                    *listing["bullets"],
                    *listing["keywords"],
                ]
            )
            assert expected[language].lower() in blob.lower()
            if language == "zh":
                assert "高腰" not in blob
            elif language == "en":
                assert "high-waist" not in blob.lower()
                assert "high waist" not in blob.lower()
            elif language == "th":
                assert "เอวสูง" not in blob
            else:
                assert "pinggang tinggi" not in blob.lower()


def test_women_titles_avoid_pants_terms_and_other_is_neutral() -> None:
    """P2：英文标题不得写 Pants/Trousers；Other 不进标题/卖点/描述。

    女裤是内裤品类，模板标题按 fit 落到 Brief/Panty/Thong；
    craft/gusset 为“其他”时输出“以洗标为准”，不虚构工艺，也不留裸 Other。
    """
    product = _women_product()
    for variant in ("stable", "social", "promo"):
        listing = build_listing(product, "shopee", "en", variant)
        title = listing["title"].lower()
        assert "pants" not in title and "trousers" not in title

    zh_listing = build_listing(product, "tiktok", "zh", "stable")
    assert "女裤" not in zh_listing["title"]
    assert "长裤" not in zh_listing["title"]
    assert "直筒裤" not in zh_listing["title"]
    assert "内裤" in zh_listing["title"]

    product.attributes["items"]["craft"]["value"] = "其他"
    product.attributes["items"]["gusset"]["value"] = "Other"
    listing = build_listing(product, "tiktok", "en", "stable")
    joined = " ".join(
        [listing["title"], listing["description"], *listing["bullets"]]
    )
    assert "Other" not in joined
    assert "care label" in listing["description"].lower()
    assert "care label" in " ".join(listing["bullets"]).lower()
    # 中文长图/套图走 detail_page 的本地化，不应把裸“其他”当工艺名。
    assert _localized("其他", "en") == "See care label"
    assert _localized("其他", "zh") == "以洗标为准"


def test_women_llm_pants_or_other_falls_back_to_template(monkeypatch) -> None:
    """模型把女裤写成 Pants 或输出 Other 占位时，整份回落女裤模板。"""
    class _Settings:
        content_mode = "deepseek"
        deepseek_api_key = "test-key"
        deepseek_model = "fake-model"

    def _fake_copy(*_args, **_kwargs):
        return {
            "title": "High-Waist Straight Pants",
            "bullets": ["Other finish", "Breathable"],
            "description": "High-waist trousers with a clean drape.",
            "keywords": ["high waist pants"],
            "model": "fake-model",
            "usage": {},
            "latency_ms": 1,
            "cost_cny": 0.0,
        }

    monkeypatch.setattr("app.services.content.get_settings", lambda: _Settings())
    monkeypatch.setattr("app.services.content.generate_copy", _fake_copy)
    listing = build_listing(_women_product(), "tiktok", "en", "stable")
    assert listing["mock"] is True
    assert listing["fallback_reason"] and "外裤/Other" in listing["fallback_reason"]
    joined = " ".join(
        [listing["title"], listing["description"], *listing["bullets"]]
    ).lower()
    assert "pants" not in joined and "trousers" not in joined
    assert "other" not in joined


def test_bra_listing_still_uses_cup_and_underbust() -> None:
    """不传 garment_type 的老商品仍是文胸，回归不受女裤分支影响。"""
    product = Product(
        id="p-bra",
        sku="BR-001",
        title="无钢圈文胸",
        image_url=None,
        attributes={
            "items": {
                "category": {"value": "文胸"},
                "cup": {"value": "3/4 杯"},
                "strap": {"value": "固定"},
                "lace": {"value": "光面"},
                "fabric": {"value": "锦纶/氨纶"},
                "craft": {"value": "无钢圈"},
                "style": {"value": "通勤"},
                "selling_points": {"value": ["舒适"]},
            }
        },
    )
    listing = build_listing(product, "tiktok", "en", "stable")
    assert {row["size"] for row in listing["size_chart"]} >= {"S", "M"}
    assert all("bust" in row for row in listing["size_chart"])


def test_women_compliance_accepts_waist_hip_and_ignores_bra_efficacy_terms() -> None:
    """女裤合规：腰/臀测量说明能过；聚拢不算功效，但抗菌仍要 warn。"""
    product = _women_product()
    content = {
        "title": "High-Waist Straight Pants",
        "bullets": ["No digging", "Breathable", "Clean drape"],
        "description": (
            "High-waist pants with a clean drape. Measure your waist and hip; "
            "Asian sizing differs. Made in China."
        ),
        "keywords": ["high waist pants", "straight leg pants"],
        "size_chart": [{"size": "M", "waist": "66-70", "hip": "90-94"}],
    }
    report = check_listing(_women_generation(product, content))
    size_check = next(item for item in report["checks"] if item["rule_id"] == "SIZE_CHART")
    assert size_check["level"] == "pass"

    # 女裤文案里即使夹了“聚拢”也不按文胸功效词扣分（内容层会另行拦截）。
    content["description"] += " 聚拢"
    report = check_listing(_women_generation(product, content))
    efficacy = next(item for item in report["checks"] if item["rule_id"] == "CLAIM_EFFICACY")
    assert efficacy["level"] == "pass"

    # 抗菌是硬违规，女裤同样不能放过。
    content["description"] = content["description"].replace("聚拢", "抗菌")
    report = check_listing(_women_generation(product, content))
    efficacy = next(item for item in report["checks"] if item["rule_id"] == "CLAIM_EFFICACY")
    assert efficacy["level"] in {"warn", "high"}


def test_women_templates_use_waist_hip_headers() -> None:
    """图片/导出模板表头按品类切换，女裤不再写 Underbust/Bust。"""
    assert size_headers_for("en", "women_panty") == ["Size", "Waist", "Hip"]
    assert size_headers_for("zh", "women_panty") == ["尺码", "腰围", "臀围"]
    assert size_headers_for("en", "bra") == ["Size", "Underbust", "Bust"]
    csv = _size_chart_csv(
        {"size_chart": [{"size": "M", "waist": "66-70", "hip": "90-94"}]},
        "women_panty",
    ).decode("utf-8-sig")
    assert csv.splitlines()[0] == "size,waist_cm,hip_cm"
    assert "underbust" not in csv


def test_api_creates_women_product_and_defaults_to_bra(client, auth) -> None:
    """ProductCreate/Out 暴露 garment_type；不传保持 bra，老前端无感。"""
    client.headers.update(auth["admin"])
    women = client.post(
        "/api/v1/products",
        json={
            "sku": f"WP-{uuid4().hex[:8]}",
            "title": "女裤",
            "garment_type": "women_panty",
        },
    )
    assert women.status_code == 201, women.text
    assert women.json()["garment_type"] == "women_panty"

    bra = client.post(
        "/api/v1/products",
        json={"sku": f"BR-{uuid4().hex[:8]}", "title": "文胸"},
    )
    assert bra.status_code == 201, bra.text
    assert bra.json()["garment_type"] == "bra"


def test_api_size_chart_validates_by_garment_type(client, auth) -> None:
    """女裤必须 waist/hip；误传 underbust/bust 返回 422 而不是静默写入。"""
    client.headers.update(auth["admin"])
    created = client.post(
        "/api/v1/products",
        json={
            "sku": f"WP-{uuid4().hex[:8]}",
            "title": "女裤",
            "garment_type": "women_panty",
        },
    ).json()
    product_id = created["id"]

    ok = client.patch(
        f"/api/v1/products/{product_id}/size-chart",
        json={"rows": [{"size": "M", "waist": "66-70", "hip": "90-94"}]},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["attributes"]["size_chart"] == [
        {"size": "M", "waist": "66-70", "hip": "90-94"}
    ]

    wrong = client.patch(
        f"/api/v1/products/{product_id}/size-chart",
        json={"rows": [{"size": "M", "underbust": "70", "bust": "84"}]},
    )
    assert wrong.status_code == 422
    assert "underbust" in wrong.json()["detail"]

    missing = client.patch(
        f"/api/v1/products/{product_id}/size-chart",
        json={"rows": [{"size": "M", "waist": "66-70"}]},
    )
    assert missing.status_code == 422
    assert "hip" in missing.json()["detail"]


def test_confirm_persists_default_size_chart_and_generation_reads_it(client, auth) -> None:
    """确认属性时补默认尺码表，生成内容必须读同一份持久化数据（P1-2）。"""
    client.headers.update(auth["admin"])
    upload = client.post(
        "/api/v1/uploads",
        files={"file": ("women-pants.png", _upload_png(), "image/png")},
    )
    product = client.post(
        "/api/v1/products",
        json={
            "sku": f"WP-{uuid4().hex[:8]}",
            "title": "女裤",
            "image_url": upload.json()["url"],
            "garment_type": "women_panty",
        },
    ).json()
    product_id = product["id"]
    assert client.post(f"/api/v1/products/{product_id}/recognize").status_code == 200
    for key in ("category", "waist_type", "fit", "fabric", "craft", "style", "gusset", "selling_points"):
        assert (
            client.patch(
                f"/api/v1/products/{product_id}/attributes",
                json={"key": key, "confirm": True},
            ).status_code
            == 200
        )

    confirmed = client.post(f"/api/v1/products/{product_id}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    chart = confirmed.json()["attributes"]["size_chart"]
    assert chart == DEFAULT_WOMEN_SIZE_CHART

    # 用户改过的值优先：PATCH 后确认不能覆盖，生成内容与 CSV 都读这一份。
    custom = [
        {"size": "S", "waist": "63-66", "hip": "87-90"},
        {"size": "M", "waist": "67–71", "hip": "91–95"},
    ]
    assert (
        client.patch(f"/api/v1/products/{product_id}/size-chart", json={"rows": custom}).status_code
        == 200
    )
    generated = client.post(
        f"/api/v1/products/{product_id}/generate",
        json={"platform": "tiktok", "language": "en", "variant": "stable"},
    )
    assert generated.status_code == 201, generated.text
    assert generated.json()["content"]["size_chart"] == custom


def test_women_default_size_chart_matches_frontend_and_sources_skip_bra() -> None:
    """默认表与前端第 2 步一致；女裤 Sources 不引用文胸尺码块。"""
    assert DEFAULT_WOMEN_SIZE_CHART[1] == {"size": "M", "waist": "67–71", "hip": "91–95"}
    codes = {item["code"] for item in SOURCES_WOMEN}
    assert "KN-SIZE-003" not in codes
    assert "KN-SIZE-011" in codes
    # P2-4：其他工艺/裆布不能裸输出 Other，统一落到可核查的洗标提示。
    assert _localized("其他", "en") == "See care label"
    assert _localized("Other", "zh") == "以洗标为准"


def test_api_annotation_fields_switches_by_garment_type(client, auth) -> None:
    """标注页字段接口按品类返回，不传默认文胸。"""
    client.headers.update(auth["admin"])
    women = client.get("/api/v1/annotations/fields?garment_type=women_panty")
    assert women.status_code == 200
    keys = [field["key"] for field in women.json()["fields"]]
    assert keys == [
        field["key"] for field in [*WOMEN_PANTY_FIELDS, *OPTIONAL_ANNOTATION_FIELDS]
    ]

    bra = client.get("/api/v1/annotations/fields")
    assert [field["key"] for field in bra.json()["fields"]] == [
        field["key"] for field in [*ANNOTATION_FIELDS, *OPTIONAL_ANNOTATION_FIELDS]
    ]


def test_api_recognize_women_product_returns_pants_fields(client, auth) -> None:
    """上传图走 mock 识别后，女裤 attributes.items 是 8 个女裤字段。"""
    client.headers.update(auth["admin"])
    upload = client.post(
        "/api/v1/uploads",
        files={"file": ("women-pants.png", _upload_png(), "image/png")},
    )
    assert upload.status_code == 200, upload.text
    created = client.post(
        "/api/v1/products",
        json={
            "sku": f"WP-{uuid4().hex[:8]}",
            "title": "女裤",
            "image_url": upload.json()["url"],
            "garment_type": "women_panty",
        },
    ).json()

    response = client.post(f"/api/v1/products/{created['id']}/recognize")
    assert response.status_code == 200, response.text
    items = response.json()["attributes"]["items"]
    assert set(items) == {field["key"] for field in WOMEN_PANTY_FIELDS}
    assert not ({"cup", "strap", "lace"} & set(items))


# 真实女裤图跑完整链路：上传→识别→确认→文案→合规→套图→长图→导出。
# 这条测试保护“女裤不是只改字段，而是六步都能走通”；AI 模特另测，
# 这里不调用视觉/文案模型（settings 已强制 mock/template）。
def test_real_women_pants_full_export(client, auth) -> None:
    client.headers.update(auth["admin"])
    image_path = (
        Path(__file__).resolve().parents[3]
        / "docs/evidence/women-panty/pants-unsplash.jpg"
    )
    if not image_path.exists():
        pytest.skip("真实女裤图未随仓库分发；本地/证据环境存在时再跑完整链路")
    upload = client.post(
        "/api/v1/uploads",
        files={"file": ("women-pants.jpg", image_path.read_bytes(), "image/jpeg")},
    )
    assert upload.status_code == 200, upload.text
    product = client.post(
        "/api/v1/products",
        json={
            "sku": f"WP-REAL-{uuid4().hex[:6]}",
            "title": "粉色高腰束脚女裤",
            "image_url": upload.json()["url"],
            "garment_type": "women_panty",
        },
    ).json()

    recognized = client.post(f"/api/v1/products/{product['id']}/recognize")
    assert recognized.status_code == 200, recognized.text
    items = recognized.json()["attributes"]["items"]
    for key in items:
        ok = client.patch(
            f"/api/v1/products/{product['id']}/attributes",
            json={"key": key, "confirm": True},
        )
        assert ok.status_code == 200, ok.text
    confirmed = client.post(f"/api/v1/products/{product['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"

    generated = client.post(
        f"/api/v1/products/{product['id']}/generate",
        json={"platform": "shopee", "language": "en", "variant": "stable"},
    )
    assert generated.status_code == 201, generated.text
    generation = generated.json()
    content = dict(generation["content"])
    content["fabric"] = "Cotton 95% / Spandex 5%"
    content["care"] = "Machine wash cold · Do not bleach · Line dry"
    content["description"] = (
        content["description"]
        + " Measure your waist and hip; Asian sizing. Made in Puning, Guangdong, China."
    )
    patched = client.patch(
        f"/api/v1/generations/{generation['id']}/content",
        json={"content": content},
    )
    assert patched.status_code == 200, patched.text

    checked = client.post(f"/api/v1/generations/{generation['id']}/compliance")
    assert checked.status_code == 200, checked.text
    assert checked.json()["score"] == 100, checked.json()
    signed = client.post(f"/api/v1/generations/{generation['id']}/confirm")
    assert signed.status_code == 200, signed.text

    image_set = client.post(f"/api/v1/products/{product['id']}/image-set/generate")
    assert image_set.status_code == 200, image_set.text
    kinds = [row["kind"] for row in image_set.json()]
    assert kinds == ["main", "selling", "material", "size", "scene"]

    long_image = client.get(f"/api/v1/products/{product['id']}/long-image.png")
    assert long_image.status_code == 200
    assert long_image.headers["content-type"] == "image/png"

    exported = client.post(f"/api/v1/generations/{generation['id']}/export", json={})
    assert exported.status_code == 200, exported.text
    with ZipFile(BytesIO(exported.content)) as archive:
        names = archive.namelist()
        assert "images/long-image.png" in names
        assert any(name.startswith("images/") for name in names)
        size_csv = archive.read("size_chart.csv").decode()
        assert "waist_cm,hip_cm" in size_csv
        assert "underbust" not in size_csv
