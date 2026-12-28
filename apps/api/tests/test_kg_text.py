"""t128：知识图谱真实语料接口（草稿→提交→复核→导出）的集成测试。"""
from __future__ import annotations

import io
import json
import logging
import zipfile
from pathlib import Path
from uuid import uuid4

from app.config import get_settings
from app.db import SessionLocal
from app.models import Annotation, KGTextSample, Product, ProductImage
from app.services.kg_text import split_for_product


def _product(
    garment_type: str = "bra",
    product_id: str | None = None,
    *,
    dataset_type: str = "annotation",
    owner_id: str | None = None,
) -> Product:
    with SessionLocal() as db:
        product = Product(
            id=product_id or str(uuid4()),
            sku=f"KG-{uuid4().hex[:10]}",
            title="测试文胸",
            image_url="/media/test.jpg",
            garment_type=garment_type,
            status="confirmed",
            attributes={},
            dataset_type=dataset_type,
            owner_id=owner_id,
        )
        db.add(product)
        db.commit()
        db.refresh(product)
        return product


def _valid_payload(product_id: str) -> dict:
    """按商品品类返回合法样例；文胸和裤装的实体类型不同。"""
    with SessionLocal() as db:
        product = db.get(Product, product_id)
        garment_type = product.garment_type if product else "bra"
    if garment_type in {"women_panty", "men_panty"}:
        return {
            "text": "高腰内裤采用纯棉面料，适合日常通勤穿着，透气舒适。",
            "entities": [
                {"id": "e1", "type": "Product", "text": "内裤", "start": 2, "end": 4},
                {"id": "e2", "type": "Fit", "text": "高腰", "start": 0, "end": 2},
                {"id": "e3", "type": "Fabric", "text": "纯棉面料", "start": 6, "end": 10},
                {"id": "e4", "type": "Scenario", "text": "通勤", "start": 15, "end": 17},
                {"id": "e5", "type": "Feature", "text": "透气", "start": 20, "end": 22},
                {"id": "e6", "type": "Feature", "text": "舒适", "start": 22, "end": 24},
            ],
            "relations": [
                {"head": "e1", "relation": "HAS_FIT", "tail": "e2"},
                {"head": "e1", "relation": "HAS_FABRIC", "tail": "e3"},
                {"head": "e1", "relation": "SUITABLE_FOR", "tail": "e4"},
                {"head": "e1", "relation": "HAS_FEATURE", "tail": "e5"},
                {"head": "e1", "relation": "HAS_FEATURE", "tail": "e6"},
            ],
            "negative": False,
        }
    return {
        "text": "无钢圈3/4杯文胸，锦纶82%氨纶18%，果冻条支撑，适合通勤穿着。",
        "entities": [
            {"id": "e1", "type": "Product", "text": "文胸", "start": 7, "end": 9},
            {"id": "e2", "type": "Craft", "text": "无钢圈", "start": 0, "end": 3},
            {"id": "e3", "type": "Cup", "text": "3/4杯", "start": 3, "end": 7},
            {"id": "e4", "type": "Fabric", "text": "锦纶82%氨纶18%", "start": 10, "end": 20},
            {"id": "e5", "type": "Scenario", "text": "通勤", "start": 29, "end": 31},
        ],
        "relations": [
            {"head": "e1", "relation": "HAS_CRAFT", "tail": "e2"},
            {"head": "e1", "relation": "HAS_CUP", "tail": "e3"},
            {"head": "e1", "relation": "HAS_FABRIC", "tail": "e4"},
            {"head": "e1", "relation": "SUITABLE_FOR", "tail": "e5"},
        ],
        "negative": False,
    }


def _make_sample(client, headers: dict, product_id: str) -> dict:
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": product_id},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _annotation(product_id: str, labeler_id: str | None) -> None:
    """给标注样衣补一行 Annotation；labeler_id=None 模拟认证上线前的历史行。"""
    with SessionLocal() as db:
        db.add(
            Annotation(
                id=str(uuid4()),
                product_id=product_id,
                labeler_id=labeler_id,
                labeler="测试标注员",
                labels={},
                status="draft",
            )
        )
        db.commit()


def test_create_sample_respects_annotation_labeler_ownership(client, auth, users):
    """labeler 只能为队列中自己可标注的标注样衣建语料；admin/未标注/历史行例外。"""
    # 1) 自己已标注的样衣：201
    own = _product("bra")
    _annotation(own.id, users["labeler"]["id"])
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": own.id},
        headers=auth["labeler"],
    )
    assert response.status_code == 201, response.text

    # 2) 他人已标注的样衣：labeler 403，detail 明确；标注人本人 201
    others = _product("bra")
    _annotation(others.id, users["labeler2"]["id"])
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": others.id},
        headers=auth["labeler"],
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "只能为自己可标注的标注样衣创建语料"
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": others.id},
        headers=auth["labeler2"],
    )
    assert response.status_code == 201, response.text

    # 3) admin 可为任意人的标注样衣创建（即使 labeler 队列隐藏）
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": others.id},
        headers=auth["admin"],
    )
    assert response.status_code == 201, response.text

    # 4) 尚未标注 annotation 的样衣：labeler 可创建
    unannotated = _product("bra")
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": unannotated.id},
        headers=auth["labeler"],
    )
    assert response.status_code == 201, response.text

    # 5) 历史 annotation 行 labeler_id 为空：与 GET /annotations/{product_id}
    #    一致，允许 labeler 首次认领/创建
    legacy = _product("bra")
    _annotation(legacy.id, None)
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": legacy.id},
        headers=auth["labeler"],
    )
    assert response.status_code == 201, response.text

    # 6) workflow 商品即使有他人的 annotation 仍先返回 422（不泄露归属）
    workflow = _product("bra", dataset_type="workflow")
    _annotation(workflow.id, users["labeler2"]["id"])
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": workflow.id},
        headers=auth["labeler"],
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "语料来源必须是标注样衣，不是六步流程样衣"

    # 7) reviewer 仍由 require_roles 拒绝 403
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": unannotated.id},
        headers=auth["reviewer"],
    )
    assert response.status_code == 403


def test_create_sample_only_accepts_annotation_products(client, auth, users):
    """语料来源必须是标注样衣；六步 workflow 样衣 422，权限逻辑不变。"""
    annotation_product = _product("bra")
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": annotation_product.id},
        headers=auth["labeler"],
    )
    assert response.status_code == 201, response.text

    workflow_product = _product("bra", dataset_type="workflow")
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": workflow_product.id},
        headers=auth["labeler"],
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "语料来源必须是标注样衣，不是六步流程样衣"
    # admin 也不能绕过来源校验
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": workflow_product.id},
        headers=auth["admin"],
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "语料来源必须是标注样衣，不是六步流程样衣"

    # labeler 仍然只能给“自己的”标注样衣建语料
    owned = _product("bra", owner_id=users["labeler2"]["id"])
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": owned.id},
        headers=auth["labeler"],
    )
    assert response.status_code == 403
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": owned.id},
        headers=auth["labeler2"],
    )
    assert response.status_code == 201


def _submit_valid(client, headers: dict, product_id: str) -> dict:
    sample = _make_sample(client, headers, product_id)
    response = client.patch(
        f"/api/v1/kg-text-samples/{sample['id']}",
        json=_valid_payload(product_id),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    response = client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/submit", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def _test_product_id() -> str:
    index = 0
    while True:
        candidate = f"kg-test-{index}"
        if split_for_product(candidate) == "test":
            return candidate
        index += 1


def test_create_draft_patch_submit_and_review(client, auth, users):
    product = _product("bra")
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": product.id},
        headers=auth["labeler"],
    )
    assert response.status_code == 201
    draft = response.json()
    assert draft["status"] == "draft"
    assert draft["text"] == ""
    assert draft["split"] == split_for_product(product.id)
    assert draft["source"] == "real"
    assert draft["category"] == "bra"

    # 草稿可半成品，不校验 offset。
    response = client.patch(
        f"/api/v1/kg-text-samples/{draft['id']}",
        json={"text": "短文案", "entities": [{"id": "e1", "type": "Product", "text": "文胸", "start": 99, "end": 101}]},
        headers=auth["labeler"],
    )
    assert response.status_code == 200
    response = client.post(
        f"/api/v1/kg-text-samples/{draft['id']}/submit", headers=auth["labeler"]
    )
    assert response.status_code == 422
    assert "offset" in response.json()["detail"] or "越界" in response.json()["detail"]

    response = client.patch(
        f"/api/v1/kg-text-samples/{draft['id']}",
        json=_valid_payload(product.id),
        headers=auth["labeler"],
    )
    assert response.status_code == 200
    response = client.post(
        f"/api/v1/kg-text-samples/{draft['id']}/submit", headers=auth["labeler"]
    )
    assert response.status_code == 200
    submitted = response.json()
    assert submitted["status"] == "submitted"

    # 提交后不能再改
    response = client.patch(
        f"/api/v1/kg-text-samples/{draft['id']}",
        json={"note": "改不了"},
        headers=auth["labeler"],
    )
    assert response.status_code == 409

    response = client.post(
        f"/api/v1/kg-text-samples/{draft['id']}/review",
        json={"decision": "approved", "note": "结构正确"},
        headers=auth["reviewer"],
    )
    assert response.status_code == 200
    reviewed = response.json()
    assert reviewed["status"] == "reviewed"
    assert reviewed["reviewer_id"] == users["reviewer"]["id"]
    assert reviewed["review_note"] == "结构正确"


def test_submit_validation_negative_and_relation(client, auth):
    product = _product("women_panty")
    sample = _make_sample(client, auth["labeler"], product.id)

    # 非法关系类型
    payload = _valid_payload(product.id)
    payload["text"] = "高腰女裤采用纯棉面料，适合日常通勤穿着，弹力舒适不紧绷。"
    payload["entities"] = [
        {"id": "e1", "type": "Product", "text": "女裤", "start": 2, "end": 4},
        {"id": "e2", "type": "Fabric", "text": "纯棉面料", "start": 8, "end": 12},
    ]
    payload["relations"] = [{"head": "e1", "relation": "MADE_OF", "tail": "e2"}]
    client.patch(f"/api/v1/kg-text-samples/{sample['id']}", json=payload, headers=auth["labeler"])
    response = client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/submit", headers=auth["labeler"]
    )
    assert response.status_code == 422
    assert "关系类型" in response.json()["detail"]

    # 端点类型不匹配（Product → Fabric 只能用 HAS_FABRIC）
    payload["relations"] = [{"head": "e1", "relation": "HAS_CRAFT", "tail": "e2"}]
    client.patch(f"/api/v1/kg-text-samples/{sample['id']}", json=payload, headers=auth["labeler"])
    response = client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/submit", headers=auth["labeler"]
    )
    assert response.status_code == 422
    assert "端点类型" in response.json()["detail"]

    # 负例必须 relations 为空且有备注
    negative = _valid_payload(product.id)
    negative["negative"] = True
    client.patch(
        f"/api/v1/kg-text-samples/{sample['id']}",
        json={**negative, "note": None},
        headers=auth["labeler"],
    )
    response = client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/submit", headers=auth["labeler"]
    )
    assert response.status_code == 422
    assert "relations 必须为空" in response.json()["detail"]
    assert "负例原因" in response.json()["detail"]

    # 合法负例（只有实体、无关系，备注说明）
    payload = _valid_payload(product.id)
    payload["negative"] = True
    payload["relations"] = []
    payload["note"] = "文案只是标题堆砌，没有可抽取关系"
    client.patch(f"/api/v1/kg-text-samples/{sample['id']}", json=payload, headers=auth["labeler"])
    response = client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/submit", headers=auth["labeler"]
    )
    assert response.status_code == 200
    assert response.json()["status"] == "submitted"


def test_review_rbac_reject_resubmit_and_self_review(client, auth):
    product = _product("men_panty")
    sample = _make_sample(client, auth["labeler"], product.id)
    client.patch(
        f"/api/v1/kg-text-samples/{sample['id']}",
        json=_valid_payload(product.id),
        headers=auth["labeler"],
    )
    client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/submit", headers=auth["labeler"]
    )

    # 其他标注员不能看/改
    response = client.get(
        f"/api/v1/kg-text-samples/{sample['id']}", headers=auth["labeler2"]
    )
    assert response.status_code == 403
    response = client.patch(
        f"/api/v1/kg-text-samples/{sample['id']}",
        json={"note": "越权"},
        headers=auth["labeler2"],
    )
    assert response.status_code == 403
    # 普通卖家不在 KG 角色里
    response = client.get("/api/v1/kg-text-samples", headers={"Authorization": ""})
    assert response.status_code == 401
    response = client.get("/api/v1/kg-text-samples", headers=auth["admin"])
    assert response.status_code == 200

    # reviewer 不能自审：让 reviewer 自己创建（admin 才能创建？reviewer 不允许创建）
    response = client.post(
        "/api/v1/kg-text-samples",
        json={"product_id": product.id},
        headers=auth["reviewer"],
    )
    assert response.status_code == 403

    # 驳回必须写意见
    response = client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/review",
        json={"decision": "rejected"},
        headers=auth["reviewer"],
    )
    assert response.status_code == 422
    response = client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/review",
        json={"decision": "rejected", "note": "关系端点写反了"},
        headers=auth["reviewer"],
    )
    assert response.status_code == 200
    rejected = response.json()
    assert rejected["status"] == "rejected"
    assert rejected["review_note"] == "关系端点写反了"

    # rejected 修改保存会回到 draft，并清复核信息
    response = client.patch(
        f"/api/v1/kg-text-samples/{sample['id']}",
        json={"note": "已修改"},
        headers=auth["labeler"],
    )
    assert response.status_code == 200
    reset = response.json()
    assert reset["status"] == "draft"
    assert reset["reviewer_id"] is None
    assert reset["review_note"] is None
    assert reset["reviewed_at"] is None


def test_list_stats_and_role_visibility(client, auth, users):
    product = _product("bra")
    sample = _make_sample(client, auth["labeler"], product.id)
    # admin 可见、reviewer 看不到草稿
    response = client.get("/api/v1/kg-text-samples", headers=auth["admin"])
    assert response.status_code == 200
    body = response.json()
    assert body["stats"]["total"] == 1 and body["stats"]["draft"] == 1
    assert body["total"] == 1
    response = client.get("/api/v1/kg-text-samples", headers=auth["reviewer"])
    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["stats"]["total"] == 0

    # labeler 只看自己的
    response = client.get("/api/v1/kg-text-samples", headers=auth["labeler"])
    assert len(response.json()["items"]) == 1
    response = client.get("/api/v1/kg-text-samples", headers=auth["labeler2"])
    assert response.json()["items"] == []

    # 提交后 reviewer 可见
    client.patch(
        f"/api/v1/kg-text-samples/{sample['id']}",
        json=_valid_payload(product.id),
        headers=auth["labeler"],
    )
    client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/submit", headers=auth["labeler"]
    )
    response = client.get("/api/v1/kg-text-samples?status=pending", headers=auth["reviewer"])
    assert len(response.json()["items"]) == 1
    assert response.json()["stats"]["submitted"] == 1


def test_export_only_reviewed_and_test_excluded_from_training(client, auth):
    # 三组商品：train/dev/test；商品 ID 用确定性搜索确保三个 split 都覆盖。
    train_product = None
    for index in range(1000):
        candidate = f"kg-train-{index}"
        if split_for_product(candidate) == "train":
            train_product = _product("bra", candidate)
            break
    assert train_product is not None
    dev_product = None
    for index in range(1000):
        candidate = f"kg-dev-{index}"
        if split_for_product(candidate) == "dev":
            dev_product = _product("women_panty", candidate)
            break
    assert dev_product is not None
    test_product = _product("men_panty", _test_product_id())

    train_sample = _submit_valid(client, auth["labeler"], train_product.id)
    dev_sample = _submit_valid(client, auth["labeler"], dev_product.id)
    test_sample = _submit_valid(client, auth["labeler"], test_product.id)
    for sample in (train_sample, dev_sample, test_sample):
        response = client.post(
            f"/api/v1/kg-text-samples/{sample['id']}/review",
            json={"decision": "approved"},
            headers=auth["reviewer"],
        )
        assert response.status_code == 200

    # 另加一条未复核的草稿，不应进入导出
    draft = _make_sample(client, auth["labeler"], train_product.id)
    # 审核员不能导出
    response = client.post("/api/v1/kg-text-samples/export", headers=auth["reviewer"])
    assert response.status_code == 403
    response = client.post("/api/v1/kg-text-samples/export", headers=auth["admin"])
    assert response.status_code == 200
    body = response.json()
    assert body["counts"]["train"] == 1
    assert body["counts"]["dev"] == 1
    assert body["counts"]["test"] == 1
    assert body["total"] == 3
    assert body["counts"]["total"] == 3
    assert body["test_frozen"] is True
    export_dir = Path(body["path"])
    assert export_dir.is_dir()
    # 显式导出不能落在公开的 /media 存储根下，否则可拼 URL 直接下载训练语料。
    assert Path(get_settings().storage_dir) not in export_dir.parents
    assert "exports" in export_dir.parts
    train_lines = [json.loads(line) for line in (export_dir / "train.jsonl").read_text().splitlines()]
    dev_lines = [json.loads(line) for line in (export_dir / "dev.jsonl").read_text().splitlines()]
    test_lines = [json.loads(line) for line in (export_dir / "frozen" / "test.jsonl").read_text().splitlines()]
    assert {item["id"] for item in train_lines} == {train_sample["id"]}
    assert {item["id"] for item in dev_lines} == {dev_sample["id"]}
    assert {item["id"] for item in test_lines} == {test_sample["id"]}
    assert draft["id"] not in {item["id"] for item in train_lines + dev_lines + test_lines}
    # 同一 product 多条样本 split 一致
    second = _make_sample(client, auth["labeler"], train_product.id)
    assert second["split"] == train_sample["split"]
    # 导出后 test 仍只在冻结目录，不回流 train/dev
    assert not any(item["split"] == "test" for item in train_lines + dev_lines)


def _product_for_split(prefix: str, split: str, garment_type: str) -> Product:
    for index in range(1000):
        candidate = f"{prefix}-{index}"
        if split_for_product(candidate) == split:
            return _product(garment_type, candidate)
    raise AssertionError(f"找不到 split={split} 的测试 product_id")


def test_export_download_zip_admin_only_and_manifest(client, auth):
    """训练包下载：空库 422、角色限制、内存 ZIP、reviewed+split 过滤、相对路径。"""
    # 空库
    response = client.post(
        "/api/v1/kg-text-samples/export/download", headers=auth["admin"]
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "暂无可导出的已复核语料"
    # 仅 admin
    for role in ("labeler", "reviewer"):
        response = client.post(
            "/api/v1/kg-text-samples/export/download", headers=auth[role]
        )
        assert response.status_code == 403

    train_product = _product_for_split("kg-dl-train", "train", "bra")
    dev_product = _product_for_split("kg-dl-dev", "dev", "women_panty")
    test_product = _product_for_split("kg-dl-test", "test", "men_panty")

    # 只有未复核草稿时也不能下载
    draft = _make_sample(client, auth["labeler"], train_product.id)
    response = client.post(
        "/api/v1/kg-text-samples/export/download", headers=auth["admin"]
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "暂无可导出的已复核语料"

    reviewed = {}
    for split, product in (
        ("train", train_product),
        ("dev", dev_product),
        ("test", test_product),
    ):
        sample = _submit_valid(client, auth["labeler"], product.id)
        response = client.post(
            f"/api/v1/kg-text-samples/{sample['id']}/review",
            json={"decision": "approved"},
            headers=auth["reviewer"],
        )
        assert response.status_code == 200
        reviewed[split] = sample

    response = client.post(
        "/api/v1/kg-text-samples/export/download", headers=auth["admin"]
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/zip")
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="kg-export-')
    assert disposition.endswith('.zip"')

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert sorted(archive.namelist()) == sorted(
            ["train.jsonl", "dev.jsonl", "frozen/test.jsonl", "manifest.json"]
        )

        def ids(name: str) -> list[str]:
            lines = archive.read(name).decode("utf-8").splitlines()
            return [json.loads(line)["id"] for line in lines]

        assert ids("train.jsonl") == [reviewed["train"]["id"]]
        assert ids("dev.jsonl") == [reviewed["dev"]["id"]]
        assert ids("frozen/test.jsonl") == [reviewed["test"]["id"]]
        assert draft["id"] not in (
            ids("train.jsonl") + ids("dev.jsonl") + ids("frozen/test.jsonl")
        )
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        assert manifest["files"] == {
            "train": "train.jsonl",
            "dev": "dev.jsonl",
            "test": "frozen/test.jsonl",
        }
        assert all(not path.startswith("/") for path in manifest["files"].values())
        assert "storage" not in json.dumps(manifest["files"])
        assert manifest["counts"] == {"train": 1, "dev": 1, "test": 1, "total": 3}
        assert manifest["total"] == 3
        assert manifest["training_total"] == 2
        assert manifest["test_frozen"] is True
        assert "sha256(product_id)" in manifest["split_rule"]
        assert manifest["exported_at"]

    # 原 JSON 落盘导出仍然可用，不因下载接口改变
    response = client.post("/api/v1/kg-text-samples/export", headers=auth["admin"])
    assert response.status_code == 200
    body = response.json()
    assert body["counts"]["train"] == 1
    assert body["counts"]["dev"] == 1
    assert body["counts"]["test"] == 1
    assert body["total"] == 3


def test_delete_kg_sample_rbac_and_no_side_effects(client, auth, users, caplog):
    """删除权限矩阵：admin 任意；labeler 仅自己 draft/rejected；reviewer 403。"""
    product = _product("bra")
    _annotation(product.id, users["labeler"]["id"])
    image_id = str(uuid4())
    with SessionLocal() as db:
        db.add(
            ProductImage(
                id=image_id,
                product_id=product.id,
                image_url="/media/test.jpg",
                filename="test.jpg",
                kind="upload",
                source="upload",
            )
        )
        db.commit()

    # 同一商品并存两条语料 + annotation + 图片：删一条不能级联删其他对象。
    draft = _make_sample(client, auth["labeler"], product.id)
    sibling = _make_sample(client, auth["admin"], product.id)
    response = client.delete(
        f"/api/v1/kg-text-samples/{draft['id']}", headers=auth["labeler"]
    )
    assert response.status_code == 204
    assert response.content == b""
    assert (
        client.get(
            f"/api/v1/kg-text-samples/{draft['id']}", headers=auth["admin"]
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/kg-text-samples/{sibling['id']}", headers=auth["admin"]
        ).status_code
        == 200
    )
    assert client.get(f"/api/v1/products/{product.id}", headers=auth["admin"]).status_code == 200
    assert (
        client.get(f"/api/v1/products/{product.id}/workflow", headers=auth["admin"]).status_code
        == 200
    )
    annotation_response = client.get(
        f"/api/v1/annotations/{product.id}", headers=auth["admin"]
    )
    assert annotation_response.status_code == 200
    assert annotation_response.json()["annotation"] is not None
    images_response = client.get(
        f"/api/v1/products/{product.id}/images", headers=auth["admin"]
    )
    assert images_response.status_code == 200
    assert [item["id"] for item in images_response.json()] == [image_id]

    # labeler 自己的 rejected 可删
    rejected = _submit_valid(client, auth["labeler"], product.id)
    response = client.post(
        f"/api/v1/kg-text-samples/{rejected['id']}/review",
        json={"decision": "rejected", "note": "需要重写"},
        headers=auth["reviewer"],
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    response = client.delete(
        f"/api/v1/kg-text-samples/{rejected['id']}", headers=auth["labeler"]
    )
    assert response.status_code == 204

    # labeler 自己的 submitted / reviewed 403，detail 精确
    submitted = _submit_valid(client, auth["labeler"], product.id)
    response = client.delete(
        f"/api/v1/kg-text-samples/{submitted['id']}", headers=auth["labeler"]
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "只能删除草稿或被驳回的自己的语料"
    assert (
        client.get(
            f"/api/v1/kg-text-samples/{submitted['id']}", headers=auth["admin"]
        ).status_code
        == 200
    )
    response = client.post(
        f"/api/v1/kg-text-samples/{submitted['id']}/review",
        json={"decision": "approved", "note": "通过"},
        headers=auth["reviewer"],
    )
    assert response.status_code == 200
    assert response.json()["status"] == "reviewed"
    response = client.delete(
        f"/api/v1/kg-text-samples/{submitted['id']}", headers=auth["labeler"]
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "只能删除草稿或被驳回的自己的语料"

    # admin 可删 reviewed（物理删除），并记录审计日志
    caplog.set_level(logging.INFO)
    response = client.delete(
        f"/api/v1/kg-text-samples/{submitted['id']}", headers=auth["admin"]
    )
    assert response.status_code == 204
    assert (
        client.get(
            f"/api/v1/kg-text-samples/{submitted['id']}", headers=auth["admin"]
        ).status_code
        == 404
    )
    assert submitted["id"] in caplog.text
    assert "reviewed" in caplog.text

    # 他人草稿：labeler 403；admin 任意可删
    other_product = _product("bra")
    other = _make_sample(client, auth["labeler2"], other_product.id)
    response = client.delete(
        f"/api/v1/kg-text-samples/{other['id']}", headers=auth["labeler"]
    )
    assert response.status_code == 403
    response = client.delete(
        f"/api/v1/kg-text-samples/{other['id']}", headers=auth["admin"]
    )
    assert response.status_code == 204

    # reviewer 无删除权限
    reviewer_target = _make_sample(client, auth["labeler2"], other_product.id)
    response = client.delete(
        f"/api/v1/kg-text-samples/{reviewer_target['id']}", headers=auth["reviewer"]
    )
    assert response.status_code == 403

    # 不存在 404
    response = client.delete(
        f"/api/v1/kg-text-samples/{uuid4()}", headers=auth["admin"]
    )
    assert response.status_code == 404


def test_batch_delete_kg_samples_rbac_partial_and_admin(client, auth, caplog):
    """批量删除语料：接口级角色、逐条权限明细、部分不存在、不级联。"""
    product = _product("bra")
    own = _make_sample(client, auth["labeler"], product.id)
    other = _make_sample(client, auth["labeler2"], product.id)
    submitted = _submit_valid(client, auth["labeler"], product.id)
    rejected = _submit_valid(client, auth["labeler"], product.id)
    response = client.post(
        f"/api/v1/kg-text-samples/{rejected['id']}/review",
        json={"decision": "rejected", "note": "需要重写"},
        headers=auth["reviewer"],
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    missing = str(uuid4())

    # reviewer 接口级 403；labeler 批量空 ids 422。
    response = client.post(
        "/api/v1/kg-text-samples/batch-delete",
        json={"ids": [own["id"]]},
        headers=auth["reviewer"],
    )
    assert response.status_code == 403
    assert (
        client.post(
            "/api/v1/kg-text-samples/batch-delete",
            json={"ids": []},
            headers=auth["labeler"],
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/kg-text-samples/batch-delete",
            json={"ids": [str(uuid4()) for _ in range(101)]},
            headers=auth["labeler"],
        ).status_code
        == 422
    )

    response = client.post(
        "/api/v1/kg-text-samples/batch-delete",
        json={
            "ids": [
                own["id"],
                other["id"],
                submitted["id"],
                rejected["id"],
                missing,
                own["id"],
            ]
        },
        headers=auth["labeler"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["deleted_ids"] == [own["id"], rejected["id"]]
    assert body["not_found_ids"] == [missing]
    assert body["failed"] == [
        {"id": other["id"], "detail": "没有权限访问该语料样本"},
        {
            "id": submitted["id"],
            "detail": "只能删除草稿或被驳回的自己的语料",
        },
    ]
    assert (
        client.get(f"/api/v1/kg-text-samples/{own['id']}", headers=auth["admin"]).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/kg-text-samples/{rejected['id']}", headers=auth["admin"]
        ).status_code
        == 404
    )
    # 失败项仍在；其他表不受影响。
    assert (
        client.get(
            f"/api/v1/kg-text-samples/{other['id']}", headers=auth["admin"]
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/kg-text-samples/{submitted['id']}", headers=auth["admin"]
        ).status_code
        == 200
    )
    assert client.get(f"/api/v1/products/{product.id}", headers=auth["admin"]).status_code == 200

    # admin 可批量删任意状态；部分不存在走 not_found；删除已提交样本写审计日志。
    caplog.set_level(logging.INFO)
    response = client.post(
        "/api/v1/kg-text-samples/batch-delete",
        json={"ids": [other["id"], submitted["id"], missing, other["id"]]},
        headers=auth["admin"],
    )
    assert response.status_code == 200
    assert response.json() == {
        "deleted_ids": [other["id"], submitted["id"]],
        "not_found_ids": [missing],
        "failed": [],
    }
    assert submitted["id"] in caplog.text
    assert (
        client.get(
            f"/api/v1/kg-text-samples/{other['id']}", headers=auth["admin"]
        ).status_code
        == 404
    )


def test_kg_text_list_returns_over_200_with_limit_500(client, auth, users) -> None:
    """t158：语料列表默认 200、上限 500；205 条旧语料用 limit=500 仍可全取。"""
    product = _product("bra")
    with SessionLocal() as db:
        db.add_all(
            [
                KGTextSample(
                    id=str(uuid4()),
                    product_id=product.id,
                    category="bra",
                    text=f"历史语料 {index}",
                    entities=[],
                    relations=[],
                    status="draft",
                    labeler_id=users["labeler"]["id"],
                    split="train",
                    source="real",
                )
                for index in range(205)
            ]
        )
        db.commit()

    response = client.get(
        "/api/v1/kg-text-samples?limit=500", headers=auth["admin"]
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == 205
    assert body["total"] == 205 and body["stats"]["total"] == 205
    default = client.get("/api/v1/kg-text-samples", headers=auth["admin"])
    assert default.status_code == 200
    assert len(default.json()["items"]) == 200


def test_submit_rejects_bra_entity_and_relation_for_panty(client, auth):
    """男裤语料不能提交 Cup/Strap/Trim 或 HAS_CUP 等文胸专属类型。"""
    product = _product("men_panty")
    sample = _make_sample(client, auth["labeler"], product.id)
    payload = _valid_payload(product.id)
    payload["entities"].append(
        {"id": "e7", "type": "Cup", "text": "3/4杯", "start": 4, "end": 8}
    )
    payload["relations"].append(
        {"head": "e1", "relation": "HAS_CUP", "tail": "e7"}
    )
    client.patch(
        f"/api/v1/kg-text-samples/{sample['id']}",
        json=payload,
        headers=auth["labeler"],
    )
    response = client.post(
        f"/api/v1/kg-text-samples/{sample['id']}/submit", headers=auth["labeler"]
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "不适用于当前品类" in detail
    assert "Cup" in detail
