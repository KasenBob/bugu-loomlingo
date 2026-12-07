from __future__ import annotations

from app.eval.service import get_eval_summary


def test_eval_summary_shape() -> None:
    summary = get_eval_summary()

    assert summary["dataset"]["cases"] == 100
    assert summary["dataset"]["fields"] == 8
    assert len(summary["recognition"]["per_field"]) == 8
    assert summary["compliance"]["samples"] == 25
    assert summary["compliance"]["rules_version"] == "0.2"
    assert summary["recognition"]["overall_accuracy"] >= 85
    assert summary["rag"]["hit_at_4"] >= 85
