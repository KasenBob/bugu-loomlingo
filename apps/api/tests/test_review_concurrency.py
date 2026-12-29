"""并发复核回归：同一条 submitted 只能成功一次，历史不能被覆盖。"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from app.db import SessionLocal
from app.kg_text_routes import review_kg_text_sample
from app.models import Annotation, KGTextSample, Product, User
from app.routes import review_annotation
from app.schemas import AnnotationReview, KGTextSampleReview
from fastapi import HTTPException


def _concurrent_review(review_fn, target_id: str, user_ids: list[str], decisions: list[str]):
    """两个线程在 barrier 后同时调用复核；返回 [(status, exception/result)]。"""
    barrier = threading.Barrier(len(user_ids))
    results: list[tuple[str, object]] = []

    def worker(user_id: str, decision: str) -> None:
        with SessionLocal() as db:
            user = db.get(User, user_id)
            assert user is not None
            barrier.wait(timeout=5)
            try:
                result = review_fn(target_id, decision, user, db)
                results.append(("ok", result))
            except HTTPException as exc:
                results.append(("error", exc.status_code))
            except Exception as exc:  # noqa: BLE001 - surface worker failures
                results.append(("exception", repr(exc)))

    with ThreadPoolExecutor(max_workers=len(user_ids)) as pool:
        futures = [
            pool.submit(worker, user_id, decision)
            for user_id, decision in zip(user_ids, decisions, strict=True)
        ]
        for future in futures:
            future.result()
    return results


def _mk_annotation_product() -> str:
    product_id = str(uuid4())
    with SessionLocal() as db:
        db.add(
            Product(
                id=product_id,
                sku=f"RACE-{uuid4().hex[:10]}",
                title="并发复核测试文胸",
                image_url="/media/test.jpg",
                garment_type="bra",
                status="annotated",
                attributes={},
                dataset_type="annotation",
            )
        )
        db.flush()
        db.add(
            Annotation(
                id=str(uuid4()),
                product_id=product_id,
                labeler_id=None,
                labeler="测试标注员",
                status="submitted",
                labels={
                    "category": "文胸",
                    "cup": "无钢圈",
                    "strap": "固定",
                    "lace": "光面",
                    "fabric": "锦纶/氨纶",
                    "craft": "果冻条",
                    "style": "通勤",
                    "selling_points": "舒适",
                },
            )
        )
        db.commit()
    return product_id


def _mk_kg_sample(labeler_id: str) -> str:
    product_id = str(uuid4())
    sample_id = str(uuid4())
    with SessionLocal() as db:
        db.add(
            Product(
                id=product_id,
                sku=f"KGRACE-{uuid4().hex[:10]}",
                title="并发复核测试文胸",
                image_url="/media/test.jpg",
                garment_type="bra",
                status="annotated",
                attributes={},
                dataset_type="annotation",
            )
        )
        db.flush()
        db.add(
            KGTextSample(
                id=sample_id,
                product_id=product_id,
                category="bra",
                text="无钢圈3/4杯文胸，锦纶82%氨纶18%，果冻条支撑，适合通勤穿着。",
                entities=[
                    {"id": "e1", "type": "Product", "text": "文胸", "start": 7, "end": 9},
                    {"id": "e2", "type": "Craft", "text": "无钢圈", "start": 0, "end": 3},
                    {"id": "e3", "type": "Cup", "text": "3/4杯", "start": 3, "end": 7},
                    {"id": "e4", "type": "Fabric", "text": "锦纶82%氨纶18%", "start": 10, "end": 20},
                    {"id": "e5", "type": "Scenario", "text": "通勤", "start": 29, "end": 31},
                ],
                relations=[
                    {"head": "e1", "relation": "HAS_CRAFT", "tail": "e2"},
                    {"head": "e1", "relation": "HAS_CUP", "tail": "e3"},
                    {"head": "e1", "relation": "HAS_FABRIC", "tail": "e4"},
                    {"head": "e1", "relation": "SUITABLE_FOR", "tail": "e5"},
                ],
                negative=False,
                status="submitted",
                labeler_id=labeler_id,
                split="train",
                source="real",
            )
        )
        db.commit()
    return sample_id


def test_annotation_review_is_serialized_and_history_is_not_lost(users):
    """两个复核员同时一个通过一个驳回：只能一个成功，历史只保留一条。"""
    product_id = _mk_annotation_product()
    reviewer_ids = [users["reviewer"]["id"], users["admin"]["id"]]
    barrier_results = _concurrent_review(
        lambda target, decision, user, db: review_annotation(
            target,
            AnnotationReview(decision=decision, note=f"并发 {decision}"),
            user,
            db,
        ),
        product_id,
        reviewer_ids,
        ["reviewed", "rejected"],
    )

    assert sorted(item[0] for item in barrier_results) == ["error", "ok"]
    error_status = next(item[1] for item in barrier_results if item[0] == "error")
    assert error_status == 409
    success = next(item[1] for item in barrier_results if item[0] == "ok")

    with SessionLocal() as db:
        annotation = db.query(Annotation).filter(Annotation.product_id == product_id).one()
        assert annotation.status == success.status
        assert [item["decision"] for item in annotation.review_history] == [success.status]
        assert len(annotation.review_history) == 1


def test_kg_review_is_serialized(users):
    """两个复核员同时复核语料：只能一个成功，另一个拿到 409。"""
    sample_id = _mk_kg_sample(users["labeler"]["id"])
    reviewer_ids = [users["reviewer"]["id"], users["admin"]["id"]]
    results = _concurrent_review(
        lambda target, decision, user, db: review_kg_text_sample(
            target,
            KGTextSampleReview(
                decision="approved" if decision == "reviewed" else "rejected",
                note=f"并发 {decision}",
            ),
            db,
            user,
        ),
        sample_id,
        reviewer_ids,
        ["reviewed", "rejected"],
    )

    assert sorted(item[0] for item in results) == ["error", "ok"], results
    # 复核员不能再看已驳回语料，可能先收到 403；admin 会收到 409。
    # 无论哪种，都不允许第二个决定落库。
    assert next(item[1] for item in results if item[0] == "error") in {403, 409}
    success = next(item[1] for item in results if item[0] == "ok")

    with SessionLocal() as db:
        sample = db.get(KGTextSample, sample_id)
        assert sample is not None
        assert sample.status == success.status
        assert sample.reviewer_id == success.reviewer_id
