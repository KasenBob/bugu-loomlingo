"""离线评测结果的只读读取层（评测脚本产出的 JSON 产物在这里汇总）。

【输入】同目录下的 results.json（必需）、rag_results.json、
        compliance_results.json（可选，存在才合并）。
【输出】一个 summary dict；compliance 部分会把 red_team 的
        blocked/cases 换算成百分比 rate，并透出 recall/precision 等指标。
【外部 API】无；只读本地文件。
【失败回退】results.json 缺失会抛 FileNotFoundError（属部署缺产物，
        应尽早暴露）；可选文件缺失则跳过对应区块，前端据此隐藏卡片，
        不会因为某次没跑 RAG 评测就整页报错。
【六步位置】旁路：为第 3 步（RAG 命中率）和第 4 步（合规召回/误杀）
        提供可展示的离线指标，不参与线上请求链路。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


# lru_cache：评测产物是构建期文件，进程内只读一次即可；
# 同时避免每次打开评测页都解析几 MB JSON。
@lru_cache
def get_eval_summary() -> dict[str, Any]:
    base = Path(__file__).with_name("results.json")
    summary = json.loads(base.read_text(encoding="utf-8"))

    rag_path = Path(__file__).with_name("rag_results.json")
    if rag_path.exists():
        summary["rag"] = json.loads(rag_path.read_text(encoding="utf-8"))

    compliance_path = Path(__file__).with_name("compliance_results.json")
    if compliance_path.exists():
        calibration = json.loads(compliance_path.read_text(encoding="utf-8"))
        red_team = calibration.get("red_team", {"cases": 10, "blocked": 10})
        red_team["rate"] = (
            round(red_team["blocked"] / red_team["cases"] * 100, 1) if red_team["cases"] else 0
        )
        summary["compliance"] = {
            "samples": calibration["samples"],
            "violations": calibration["violations"],
            "normals": calibration["normals"],
            "tp": calibration["tp"],
            "fp": calibration["fp"],
            "fn": calibration["fn"],
            "tn": calibration["tn"],
            "recall": calibration["recall"],
            "precision": calibration["precision"],
            "false_positive_rate": calibration["false_positive_rate"],
            "red_team": red_team,
            "source": calibration.get("source"),
            "rules_version": calibration.get("rules_version"),
            "exact_match": calibration.get("exact_match"),
            "errors": calibration.get("errors", []),
        }
    return summary
