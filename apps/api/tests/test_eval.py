"""中文导读
--------
``/api/v1/eval/summary`` 的结构契约与最低质量线；前端 ``/eval`` 看板依赖这些字段名。
"""

from __future__ import annotations

from app.eval.service import get_eval_summary


# 保护评测汇总的结构与最低质量线：100 条用例、8 属性、25 条合规样本、
# 整体准确率 ≥85、RAG hit@4 ≥85。前端 /eval 看板直接消费这份结构，字段改名会白屏。
def test_eval_summary_shape() -> None:
    summary = get_eval_summary()

    assert summary["dataset"]["cases"] == 100
    assert summary["dataset"]["fields"] == 8
    assert len(summary["recognition"]["per_field"]) == 8
    assert summary["compliance"]["samples"] == 25
    assert summary["compliance"]["rules_version"] == "0.2"
    assert summary["recognition"]["overall_accuracy"] >= 85
    assert summary["rag"]["hit_at_4"] >= 85
