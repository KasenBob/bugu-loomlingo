"""Recognition service.

MVP uses a deterministic mock so the vertical slice can run without model
credentials. Replace `recognize` with Qwen-VL / GPT-4o when the API key and
the 200-image annotation set are ready.
"""

from __future__ import annotations

from typing import Any

MOCK_ITEMS: dict[str, dict[str, Any]] = {
    "category": {"value": "文胸", "confidence": 0.98, "evidence": "杯型轮廓"},
    "cup": {"value": "3/4 杯", "confidence": 0.95, "evidence": "杯面覆盖范围"},
    "strap": {"value": "可拆卸", "confidence": 0.74, "evidence": "肩带扣"},
    "lace": {"value": "无痕冰丝", "confidence": 0.86, "evidence": "面料光泽"},
    "fabric": {"value": "锦纶 82% / 氨纶 18%", "confidence": 0.89, "evidence": "洗标/工艺单"},
    "craft": {"value": "果冻条 / 无钢圈 / 无感标签", "confidence": 0.94, "evidence": "工艺结构"},
    "style": {"value": "通勤 / 无痕", "confidence": 0.91, "evidence": "整体版型"},
    "selling_points": {"value": ["聚拢", "不勒", "透气", "无痕"], "confidence": 0.90, "evidence": "结构化卖点"},
}


def recognize(image_url: str | None) -> dict[str, Any]:
    return {
        "items": MOCK_ITEMS,
        "overall_confidence": 0.932,
        "model": "mock-v0",
        "mock": True,
        "image_url": image_url,
        "latency_ms": 1200,
    }
