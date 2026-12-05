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
    return summary
