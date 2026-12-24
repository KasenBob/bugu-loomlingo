# 男裤 P2 成分 LLM 收口

任务：t62（attempt `78fb3797-f96c-4666-9d3d-1a3a0907c886`）。修 t61 唯一 P1：LLM 合规轨覆盖 COMPOSITION 本地文案，且 4744 出现 85/79 波动。未改前端、未 commit。

## 根因

`compliance_llm._normalize()` 之前直接采用 LLM 返回的 `level/message/suggestion`：

- LLM 会把 COMPOSITION 的 fixed message 改写成“洗护完整，但成分仅写……”，弹窗缺少“按洗标填写”“不能用 care label 代替”；
- LLM 偶尔在别的规则多加一个 `warn`，导致同一份 4744 出现 `85` / `79` 两个分数。

本地规则 `compliance.check_listing()` 已经能稳定判出 `COMPOSITION=high` 和固定文案，因此 LLM 轨不应再改级。

## 修复

文件：`apps/api/app/services/compliance_llm.py`。

1. `_normalize()` 先算一次本地 `check_listing()`：
   - 本地 `COMPOSITION=high` 时，**整份报告直接返回本地结果**，`rules_version` 仍标 `0.3.1-llm`；分数固定 85、1 high、export_allowed=false，message/suggestion 固定。
   - 本地 `COMPOSITION=pass` 时，COMPOSITION 的 level/message/suggestion 也由本地决定，LLM 不能把 pass 改成 warn。
2. `_normalize_single()` 同样本地优先：COMPOSITION 与本地 high 直接返回本地检查；单条重查不会换文案/换级。
3. `compliance.py` 的 `FIBER_NAMES` 补泰语/印尼语纤维名（`ไนลอน`、`สแปนเด็กซ์`、`ผ้าฝ้าย`、`โพลีเอสเตอร์`、`katun`、`poliester`、`nilon`），避免本地 COMPOSITION 对本地化模板误判。
4. 两个提交合规测试的种子文案补齐真实成分/尺码/原产地；语义 warning 从 COMPOSITION 改为 ORIGIN（因为 COMPOSITION 现在由本地定级，测试不再拿它验证“伪造 checks 被重算”）。

固定文案（high 时 message 与 suggestion 都是它）：

> 未填写真实纤维名称与百分比，不能导出；请按洗标在属性或合规修正中填写，例如 92% Polyester / 8% Spandex；不能用 care label 代替成分。

## 回归

新增 `apps/api/tests/test_men_panty.py::test_llm_composition_local_message_stable`：

- mock LLM 返回 `COMPOSITION=high` + 改写文案，连续 3 次 `assess_compliance`：
  - score 恒为 85；
  - counts 恒为 `{pass:7, warn:0, high:1}`；
  - `export_allowed=False`；
  - message/suggestion 逐字等于固定文案。
- 同测试内 4743 真实 `92% Polyester / 8% Spandex` → 100/可导出。
- t60 的伪造百分比测试继续保留：`100% care label`、`care label 100%`、`92% Polyester / 8%`、合计 110% 均 high/blocked。

真实 LLM 复验（同一 4744 generation 连续 3 次）：

```bash
cd apps/api
uv run python - <<'PY'
from sqlalchemy import desc, select
from app.db import SessionLocal
from app.models import Generation, Product
from app.services.compliance import COMPOSITION_ACTION
from app.services.compliance_llm import assess_compliance

with SessionLocal() as db:
    product = db.scalar(select(Product).where(Product.title == "IMG_4744"))
    generation = db.scalar(
        select(Generation)
        .where(Generation.product_id == product.id)
        .order_by(desc(Generation.created_at))
    )
    for i in range(3):
        report = assess_compliance(generation)
        comp = next(c for c in report["checks"] if c["rule_id"] == "COMPOSITION")
        print(i, report["score"], report["counts"], report["export_allowed"], comp["message"] == COMPOSITION_ACTION)
PY
```

输出：

```text
0 85 {'pass': 7, 'warn': 0, 'high': 1} False True
1 85 {'pass': 7, 'warn': 0, 'high': 1} False True
2 85 {'pass': 7, 'warn': 0, 'high': 1} False True
```

4743 同法连续 3 次均 `100 True {'pass': 8, 'warn': 0, 'high': 0}`。

## 自动化

| 命令 | 结果 |
|---|---|
| `cd apps/api && uv run pytest -q` | **171 passed, 2 warnings in 23.20s** |
| `uv run ruff check app/services/compliance_llm.py app/services/compliance.py tests/test_men_panty.py tests/test_compliance_llm.py tests/test_api_integration.py` | **All checks passed!** |
| `git diff --check` | **0** |

## 边界

- COMPOSITION 现在以本地规则为唯一判级来源：LLM 不再能“放宽”或“加严”成分规则；这符合 t60 B 口径，也牺牲了模型对成分语义的额外判断。
- 本地规则只能校验“格式真实”（纤维名 + 百分比合计），不能验证实物成分；仍需人工按洗标/检测报告复核。
- 未改前端、未 commit。
