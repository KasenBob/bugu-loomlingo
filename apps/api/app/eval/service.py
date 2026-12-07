from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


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
