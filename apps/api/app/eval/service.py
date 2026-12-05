from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


@lru_cache
def get_eval_summary() -> dict[str, Any]:
    path = Path(__file__).with_name("results.json")
    return json.loads(path.read_text(encoding="utf-8"))
