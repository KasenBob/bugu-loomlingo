"""合规规则评测：用 25 条人工标注样本算规则版的召回/精确率，并写评测产物。

用途
----
``app/eval/compliance_cases.json`` 是人工标注的“文案片段 + 期望命中的规则 id”
（13 条违规、12 条正常）。本脚本把每条样本伪造成 Generation 交给
``check_listing``（规则兜底版，不调 LLM），逐规则统计 tp/fp/fn，再算整体
recall / precision / 误报率 / 精确匹配率，同时记录漏判与误判明细，写入
``app/eval/compliance_results.json`` 供 ``GET /api/v1/eval/summary`` 和前端看板使用。

运行命令
--------
    cd apps/api
    uv run python scripts/eval_compliance.py    # 文件形式也能跑：脚本自己把项目根加进 sys.path
    # 或 uv run python -m scripts.eval_compliance

前置环境
--------
- 纯本地计算，不需要数据库、不需要 API Key（只读 JSON + 调规则函数）；
- 依赖已装好（``uv sync``）。

会写哪些文件
------------
覆盖写 ``apps/api/app/eval/compliance_results.json``。不写数据库。

是否可重复执行
--------------
可以。输入固定、规则版本固定，结果稳定；唯一变化是 ``rules_version`` 与输出内容。

破坏性操作
----------
只覆盖 ``compliance_results.json``；该文件是评测产物，可随时重跑重建。

坑
--
- 样本是人工标注，不是平台官方判定，``note`` 字段已写明，答辩时别夸大；
- ``red_team`` 的 10/10 是同期红队测试的固定结论，不随本脚本输入变化；
- 这里评测的是规则兜底版；线上默认走 LLM 版（``compliance_llm.py``），
  其校准结果另有记录，两者不要混为一谈。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

# 脚本允许用文件形式（python scripts/eval_compliance.py）运行，所以手动把
# apps/api 加进 sys.path，否则 `import app...` 会失败。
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
        # 规则函数只用到 id/content/platform 三个属性，用 SimpleNamespace 伪造即可，
        # 不必真的建一条数据库记录。
        generation = SimpleNamespace(
            id=case["id"],
            content=case["content"],
            platform=case.get("platform", "tiktok"),
        )
        result = check_listing(generation)  # type: ignore[arg-type]
        # 只有非 pass 的检查才算“判定为违规”；pass 表示该规则未命中。
        predicted = {item["rule_id"] for item in result["checks"] if item["level"] != "pass"}
        predicted_by_case[case["id"]] = predicted
        result_by_case[case["id"]] = result

    rule_ids = sorted(
        {rule for case in cases for rule in case["expected"]}
        | {rule for predicted in predicted_by_case.values() for rule in predicted}
    )
    per_rule = {}
    for rule_id in rule_ids:
        # 逐规则算混淆矩阵：tp=该报的报了，fp=不该报的报了，fn=该报的漏了。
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
