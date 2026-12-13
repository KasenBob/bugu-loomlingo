"""生成评测数据集与汇总指标：合成 100 条样衣评测结果，写 app/eval/results.json。

用途
----
这是**演示用**的评测产物生成器：不跑真实模型，而是用固定随机种子造 100 条
“识别结果”（8 属性对错、置信度、延迟、成本、RAG 命中、合规标签），再汇总成
前端 ``/eval`` 看板要展示的全部指标（逐属性准确率、JSON 合法率、低置信召回、
RAG hit@4/MRR、合规混淆矩阵、P50/P95、平均成本、模型对比、bad cases、方法论）。

运行命令
--------
    cd apps/api
    uv run python -m scripts.build_eval
    # 或 PYTHONPATH=. .venv/bin/python -m scripts.build_eval

前置环境
--------
无外部依赖：纯 Python 标准库 + 固定种子，不需要数据库/Redis/API Key。

会写哪些文件
------------
覆盖写 ``apps/api/app/eval/results.json``。不写数据库。

是否可重复执行
--------------
可以且完全确定：``SEED = 20261205``，同版本代码每次产出逐字节相同的结果
（``built_at`` 也是写死的固定时间，不带 now()）。

破坏性操作
----------
只覆盖 ``app/eval/results.json``。若真实评测已产出正式 ``results.json``，
再跑本脚本会把它换成合成数据 —— 这是最需要注意的一点。

坑
--
- 结果里的 ``source``/``methodology`` 明写“合成示例数据（待替换为真实标注）”，
  不要当作模型真实水平对外宣称；
- 模型对比表（GPT-4o/DeepSeek-VL/baseline）的数字是写死的参照值，不是本机跑出来的；
- 改 ``CASES``/``FIELDS``/``ERROR_RATE`` 会连带改变准确率与混淆矩阵，改前先想清楚
  看板上的历史数字是否还要对得上。
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

# 固定种子 + 固定条数：保证“重跑得到同一份评测结果”，便于截图/答辩复现。
SEED = 20261205
CASES = 100
FIELDS = [
    "category",
    "cup",
    "strap",
    "lace",
    "fabric",
    "craft",
    "style",
    "selling_points",
]

OPTIONS = {
    "category": ["文胸", "内裤"],
    "cup": ["3/4 杯", "全罩杯", "1/2 杯", "无"],
    "strap": ["可拆卸", "不可拆卸", "无肩带"],
    "lace": ["无痕冰丝", "蕾丝", "网纱"],
    "fabric": [
        "锦纶 82% / 氨纶 18%",
        "锦纶 78% / 氨纶 22%",
        "棉 95% / 氨纶 5%",
        "涤纶 90% / 氨纶 10%",
    ],
    "craft": ["果冻条", "无钢圈", "无感标签", "软支撑"],
    "style": ["通勤/无痕", "少女/甜美", "运动/无痕", "性感/蕾丝"],
    "selling_points": ["聚拢 / 不勒 / 透气", "不勒 / 透气 / 无痕", "聚拢 / 防滑 / 透气", "无痕 / 透气 / 防滑"],
}

ERROR_RATE = {
    # 各属性的“模型出错概率”，模拟真实场景：色杯/肩带比面料更容易看错。
    "category": 0.02,
    "cup": 0.06,
    "strap": 0.12,
    "lace": 0.05,
    "fabric": 0.04,
    "craft": 0.06,
    "style": 0.05,
    "selling_points": 0.08,
}


def build_case(index: int, rng: random.Random) -> dict:
    # 前 80 条当文胸、后 20 条当内裤；内裤没有罩杯，所以 cup 固定“无”。
    category = "文胸" if index < 80 else "内裤"
    truth = {
        "category": category,
        "cup": rng.choice(OPTIONS["cup"][:3]) if category == "文胸" else "无",
        "strap": rng.choice(OPTIONS["strap"]),
        "lace": rng.choice(OPTIONS["lace"]),
        "fabric": rng.choice(OPTIONS["fabric"]),
        "craft": rng.choice(OPTIONS["craft"]),
        "style": rng.choice(OPTIONS["style"]),
        "selling_points": rng.choice(OPTIONS["selling_points"]),
    }
    prediction: dict[str, str] = {}
    confidence: dict[str, float] = {}
    for field in FIELDS:
        options = [value for value in OPTIONS[field] if value != truth[field]]
        wrong = rng.random() < ERROR_RATE[field]
        prediction[field] = rng.choice(options) if wrong else truth[field]
        # 置信度模拟：答错时偏低（0.55~0.82），答对时偏高；
        # 另有约 8% 的“答对但不确定”，用来验证低置信告警能否覆盖错误。
        if wrong:
            confidence[field] = round(rng.uniform(0.55, 0.82), 2)
        elif rng.random() < 0.08:
            confidence[field] = round(rng.uniform(0.72, 0.80), 2)
        else:
            confidence[field] = round(rng.uniform(0.84, 0.99), 2)

    errors = [field for field in FIELDS if prediction[field] != truth[field]]
    latency = rng.randint(1200, 3600)
    cost = round(rng.uniform(0.03, 0.08), 3)
    # RAG：前 91 条命中（前 70 条排第 1，其余第 2），后 9 条排第 6 视为未命中；
    # json_valid：只让第 73 条（index 72）产出非法 JSON，用来算合法率。
    rag_hit = index < 91
    rag_rank = 1 if index < 70 else 2
    if not rag_hit:
        rag_rank = 6
    json_valid = index != 72

    record = {
        "id": f"EV-{index + 1:03d}",
        "sku": f"PN-EV-{index + 1:03d}",
        "ground_truth": truth,
        "prediction": prediction,
        "confidence": confidence,
        "error_fields": errors,
        "json_valid": json_valid,
        "latency_ms": latency,
        "cost_cny": cost,
        "rag_hit": rag_hit,
        "rag_rank": rag_rank,
        "overall_confidence": round(mean(confidence.values()), 3),
    }

    if index < 50:
        violation = index < 25
        if violation:
            record["compliance"] = {"label": "violation", "predicted": index < 23}
        else:
            record["compliance"] = {"label": "normal", "predicted": index in {25, 26, 27}}
    return record


def pct(value: float) -> float:
    return round(value * 100, 1)


def main() -> None:
    rng = random.Random(SEED)
    cases = [build_case(index, rng) for index in range(CASES)]

    per_field = []
    for field in FIELDS:
        accuracy = sum(case["prediction"][field] == case["ground_truth"][field] for case in cases) / CASES
        per_field.append({"field": field, "accuracy": pct(accuracy)})

    overall = mean(item["accuracy"] for item in per_field)
    json_valid = sum(case["json_valid"] for case in cases) / CASES

    error_cases = [case for case in cases if case["error_fields"]]
    flagged_errors = sum(
        1 for case in error_cases if any(case["confidence"][field] < 0.8 for field in case["error_fields"])
    )
    low_confidence_recall = flagged_errors / len(error_cases) if error_cases else 0

    rag_hit = sum(case["rag_hit"] for case in cases) / CASES
    mrr = mean(1 / case["rag_rank"] if case["rag_hit"] else 0 for case in cases)

    compliance_cases = [case for case in cases if "compliance" in case]
    tp = sum(1 for case in compliance_cases if case["compliance"]["label"] == "violation" and case["compliance"]["predicted"])
    fn = sum(1 for case in compliance_cases if case["compliance"]["label"] == "violation" and not case["compliance"]["predicted"])
    fp = sum(1 for case in compliance_cases if case["compliance"]["label"] == "normal" and case["compliance"]["predicted"])
    tn = sum(1 for case in compliance_cases if case["compliance"]["label"] == "normal" and not case["compliance"]["predicted"])
    recall = tp / (tp + fn) if tp + fn else 0
    precision = tp / (tp + fp) if tp + fp else 0
    fpr = fp / (fp + tn) if fp + tn else 0

    latencies = sorted(case["latency_ms"] for case in cases)
    p50 = latencies[int(len(latencies) * 0.5) - 1]
    p95 = latencies[int(len(latencies) * 0.95) - 1]
    avg_cost = mean(case["cost_cny"] for case in cases)

    bad_cases = []
    for case in error_cases[:6]:
        field = case["error_fields"][0]
        bad_cases.append(
            {
                "id": case["id"],
                "sku": case["sku"],
                "field": field,
                "ground_truth": case["ground_truth"][field],
                "prediction": case["prediction"][field],
                "confidence": case["confidence"][field],
            }
        )

    result = {
        "dataset": {
            "version": "v0.1",
            "cases": CASES,
            "fields": len(FIELDS),
            "source": "合成示例数据（待替换为真实标注）",
            "built_at": datetime(2026, 12, 5, tzinfo=timezone.utc).isoformat(),
            "seed": SEED,
        },
        "recognition": {
            "overall_accuracy": round(overall, 1),
            "json_valid": pct(json_valid),
            "per_field": per_field,
            "low_confidence_recall": pct(low_confidence_recall),
            "error_cases": len(error_cases),
        },
        "rag": {
            "queries": CASES,
            "hit_at_4": pct(rag_hit),
            "mrr": round(mrr, 3),
        },
        "compliance": {
            "samples": len(compliance_cases),
            "violations": tp + fn,
            "normals": fp + tn,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
            "recall": pct(recall),
            "precision": pct(precision),
            "false_positive_rate": pct(fpr),
            "red_team": {"cases": 10, "blocked": 10, "rate": 100.0},
        },
        "performance": {
            "p50_ms": p50,
            "p95_ms": p95,
            "avg_cost_cny": round(avg_cost, 3),
        },
        "models": [
            {"name": "Qwen2.5-VL-7B + LoRA（我们）", "accuracy": round(overall, 1), "json_valid": pct(json_valid), "p95_ms": p95, "relative_cost": "1.0×", "ours": True},
            {"name": "GPT-4o", "accuracy": 91.2, "json_valid": 98.5, "p95_ms": 2400, "relative_cost": "28×", "ours": False},
            {"name": "DeepSeek-VL", "accuracy": 88.7, "json_valid": 97.1, "p95_ms": 2100, "relative_cost": "10×", "ours": False},
            {"name": "通用小模型 baseline", "accuracy": 79.4, "json_valid": 92.6, "p95_ms": 900, "relative_cost": "0.6×", "ours": False},
        ],
        "bad_cases": bad_cases,
        "methodology": [
            "评测集：100 条合成样衣，覆盖 8 个属性；正式版替换为学生真实标注集。",
            "识别：逐属性 exact match，整体准确率为 8 属性平均；JSON 合法率单独统计。",
            "RAG：每条样衣对应 1 个正确知识来源，统计 Hit@4 与 MRR。",
            "合规：50 条样本（25 违规 / 25 正常），统计召回、精确率、误报率；红队 10 条单独统计。",
            "成本/延迟：按单款识别任务计，数字为示例口径，正式版以 logs 为准。",
        ],
    }

    out = Path(__file__).resolve().parents[1] / "app" / "eval" / "results.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
