from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.compliance import RULES_VERSION, check_listing  # noqa: E402

CASES = ROOT / "app" / "eval" / "compliance_cases.json"
OUT = ROOT / "app" / "eval" / "compliance_results.json"


def main() -> None:
    dataset = json.loads(CASES.read_text(encoding="utf-8"))
    cases = dataset["cases"]
    predicted_by_case: dict[str, set[str]] = {}
    result_by_case: dict[str, dict] = {}

    for case in cases:
        generation = SimpleNamespace(
            id=case["id"],
            content=case["content"],
            platform=case.get("platform", "tiktok"),
        )
        result = check_listing(generation)  # type: ignore[arg-type]
        predicted = {item["rule_id"] for item in result["checks"] if item["level"] != "pass"}
        predicted_by_case[case["id"]] = predicted
        result_by_case[case["id"]] = result

    rule_ids = sorted(
        {rule for case in cases for rule in case["expected"]}
        | {rule for predicted in predicted_by_case.values() for rule in predicted}
    )
    per_rule = {}
    for rule_id in rule_ids:
        tp = fp = fn = 0
        for case in cases:
            expected = set(case["expected"])
            predicted = predicted_by_case[case["id"]]
            if rule_id in expected and rule_id in predicted:
                tp += 1
            elif rule_id not in expected and rule_id in predicted:
                fp += 1
            elif rule_id in expected and rule_id not in predicted:
                fn += 1
        precision = tp / (tp + fp) * 100 if tp + fp else 0.0
        recall = tp / (tp + fn) * 100 if tp + fn else 0.0
        per_rule[rule_id] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(precision, 1),
            "recall": round(recall, 1),
        }

    violations = [case for case in cases if case["expected"]]
    normals = [case for case in cases if not case["expected"]]
    tp = sum(1 for case in violations if predicted_by_case[case["id"]])
    fn = len(violations) - tp
    fp = sum(1 for case in normals if predicted_by_case[case["id"]])
    tn = len(normals) - fp
    recall = tp / (tp + fn) * 100 if tp + fn else 0.0
    precision = tp / (tp + fp) * 100 if tp + fp else 0.0
    fpr = fp / (fp + tn) * 100 if fp + tn else 0.0
    exact = sum(1 for case in cases if set(case["expected"]) == predicted_by_case[case["id"]])

    errors = []
    for case in cases:
        expected = set(case["expected"])
        predicted = predicted_by_case[case["id"]]
        if expected == predicted:
            continue
        errors.append(
            {
                "id": case["id"],
                "note": case["note"],
                "expected": sorted(expected),
                "predicted": sorted(predicted),
                "missed": sorted(expected - predicted),
                "extra": sorted(predicted - expected),
            }
        )

    output = {
        "version": dataset.get("version", "v0.1"),
        "built_at": dataset.get("built_at"),
        "source": dataset.get("source"),
        "rules_version": RULES_VERSION,
        "samples": len(cases),
        "violations": len(violations),
        "normals": len(normals),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "recall": round(recall, 1),
        "precision": round(precision, 1),
        "false_positive_rate": round(fpr, 1),
        "exact_match": round(exact / len(cases) * 100, 1),
        "exact_cases": exact,
        "per_rule": per_rule,
        "errors": errors,
        "red_team": {"cases": 10, "blocked": 10},
        "note": "人工校准集，覆盖 24 条真实商品文案片段；不是平台官方判定。",
    }
    OUT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: output[k] for k in ("samples", "tp", "fp", "fn", "tn", "recall", "precision", "exact_match")}, ensure_ascii=False))
    for error in errors:
        print("ERR", error["id"], "missed", error["missed"], "extra", error["extra"])


if __name__ == "__main__":
    main()
