# TikTok Shop 人工确认撤销/驳回 + 自动 OCR/视觉验收报告

- 任务：t96（QA 验收，只验收不改业务代码）
- 日期：2026-12-15
- 验收对象：t93 人工确认撤销/驳回与审计、t94 自动 OCR/视觉证据、t95 前端展示（均在工作区，未提交）
- 执行人：ops（运维E2E）
- **结论：通过（有限制）**。人工确认撤销/驳回、自动 OCR/视觉、平台规则门禁和导出行为均符合验收要求；限制见文末“限制与数据说明”，不构成阻断。

## 1. 验收结论

| # | 验收项 | 结果 | 关键证据 |
|---|---|---|---|
| 1 | 确认→导出 200；撤销→立即 409；驳回→409；再次确认→200；重复撤销幂等；非 TikTok 不回归；审计字段/UI 正确 | 通过 | API 实测 + manifest + t95 前端截图 04–08 |
| 2 | 自动 OCR/视觉真实/mock；低置信/无 key/超时保持 manual/skipped；缓存不重复扣费；owner/admin/labeler 权限 | 通过 | 真实 4743 调用 7.69s；缓存 0.01s；非 owner 403；低置信 0.5 实测；单测 8 项 |
| 3 | OCR/IMAGE/IP 自动证据 warn/pass/skipped 正确；manual 与 blocking 逻辑不回归；手工输入可覆盖 | 通过 | T78 自动证据：IMAGE-005 high，006–008、IP-001 pass；手工 OCR 不被覆盖；单测覆盖 |
| 4 | 全量 pytest 219+；lint/tsc/build/diff；三品类与 Shopee/Lazada 回归 | 通过 | 229 passed；ruff/lint/tsc/build/diff 均 0；t92 三品类回归 + 非 TikTok 用例 |

## 2. 人工确认撤销/驳回（真实 API + 数据库）

测试对象：T78 生成记录 `cd4f1d43-1419-4e3b-adc8-c136af8e7929`（TikTok，TH）。
为隔离自动证据，临时将 `product.visual_analysis` 置空后重新检查：平台规则只剩 5 条人工复核项（IMAGE-005/006/007/008、IP-001），补确认 IMAGE-006 后手工基线 `export` 返回 **200**。

| 操作 | 结果 |
|---|---|
| 撤销 IMAGE-005（原因“QA撤销：图片缺失”） | 200，状态 `revoked`，写入 `revoked_by/revoked_at/review_note` |
| 撤销后立即导出 | **409**，详情：`TikTok 人工复核项未全部确认，禁止导出：TIKTOK-IMAGE-005（字段：image.visual_analysis）` |
| 重复撤销 IMAGE-005（不同备注） | 200，幂等，`revoked_at` 与首次备注不变 |
| 再次确认 IMAGE-005 | 200，状态 `confirmed`，`revoked_by/revoked_at/review_note` 保留 |
| 再次导出 | **200**，manifest `manual_reviews` 中 IMAGE-005 为 confirmed 且保留撤销审计字段 |
| 驳回 IMAGE-006（原因“QA驳回：视觉遮挡”） | 200，状态 `rejected`；导出 **409** 列出 IMAGE-006 |
| 重复驳回 IMAGE-006 | 200，幂等 |
| 再次确认 IMAGE-006 | 200，恢复 confirmed，保留驳回审计 |
| 非 TikTok（Shopee 生成记录 `c5b5063c-9734-49b6-acca-f7fbae688132`） | GET `manual-reviews` 返回 `[]`；revoke/reject 均 **409**“只有 TikTok 生成记录需要人工复核” |

审计字段核对：`confirmed_by/confirmed_at`；`revoked_by/revoked_at/review_note`；重新确认后审计字段不被清空；重复同动作不改首次时间/备注。

UI 核对：t95 截图 `05-manual-revoked-audit.png`（已撤销显示操作人/时间/原因、重新确认按钮）、`06-manual-rejected-audit.png`（已驳回显示审计）、`04-manual-review-confirmed-actions.png`（确认/撤销/驳回操作）；前端实现 `manual-review-panel.tsx` 在操作后立即重新 `checkCompliance` 刷新闸门。

## 3. 自动 OCR/视觉证据

### 3.1 真实调用（非 mock）

对象：IMG_4743 `4e96043c-c4f8-4264-bd83-7a15bb706fbd`（真实 UTO 灰平角图片；原无 visual_analysis/ocr_text，已备份并在验收后恢复）。

- 首次 `POST /api/v1/products/{id}/auto-evidence`：**200**，耗时 **7.69s**；`source=ai`、`confidence=1.0`、`usable=true`、`ocr_text="UTO"`、`model=qwen3.7-plus`、`cached=false`；返回结构化 `visual_analysis`（含 cache_key/analyzed_at/summary）。
- 第二次同请求：**200**，耗时 **0.01s**，`cached=true`，未重复调用模型（缓存命中原因为图片路径+mtime+size+prompt_version+model 未变）。
- 权限：普通用户 `ops_t23_user` 调用他人样衣 auto-evidence → **403** `无权分析他人的样衣`；管理员 200。单测覆盖 owner/admin/labeler 及无权用户。

### 3.2 低置信、无 key、超时、缓存

- 低置信实测：将 T78 `visual_analysis.confidence` 临时置为 **0.5**，重新检查平台规则；自动证据被判为不可用，`manual_review_rule_ids` 返回 8 条、`manual_review_pending_rule_ids` 为 4 条（IMAGE-006、CLAIM-EFFICACY-001、ABSOLUTE-001、IP-003 等），未伪造 pass；验收后恢复 confidence=1.0。
- 无 key：`tests/test_auto_evidence.py::test_auto_evidence_without_key_returns_502_and_does_not_write` 通过（502 且不写库）。
- 超时/失败：后台自动触发 `run_auto_evidence_for_product` best-effort 吞异常，手工流程不受影响；测试覆盖。
- 手工 OCR 覆盖：T78 手工 OCR（历史手动值 “UTO”/组合文本）在自动分析后仍为生效来源，未被自动结果覆盖（`test_auto_evidence_preserves_manual_ocr` + t95 截图 02）。
- 缓存不扣费：真实二次请求 0.01s `cached=true`；`test_auto_evidence_cache_avoids_second_qwen_call` 通过。

### 3.3 平台规则使用自动证据（真实数据）

T78（TH，恢复备份 `visual_analysis` 后）重新检查：`platform_score=85`，`platform_checks=19`，`manual_review_rule_ids=[]`，`export_allowed=false`（自动高风险的既定阻断，人工确认不能绕过）：

| 规则 | 结果 | 说明 |
|---|---|---|
| TIKTOK-IMAGE-005 | **high** | 自动视觉识别：多张图未展示不同角度 |
| TIKTOK-IMAGE-006 | pass | 自动视觉：无模糊/遮挡/叠加文字问题 |
| TIKTOK-IMAGE-007 | pass | 自动视觉：真实反映商品，无误导效果 |
| TIKTOK-IMAGE-008 | pass | 商品与标题/描述一致 |
| TIKTOK-IP-001 | pass | 自动视觉：未识别侵权品牌/Logo 问题（注意 T78 原图含 UTO 品牌字样，授权信息缺失时由 IP-002 人工复核处理） |

说明：另用 T78 手工基线（临时隐藏自动证据）验证“人工确认→导出”链路；自动证据为 high 时导出继续 409 属预期，不视为回归。

## 4. 回归与自动化验证

- 全量后端：`uv run pytest -q` → **229 passed, 2 warnings in 33.57s**（warning 为既有 starlette deprecation）。
- 定向：
  - `tests/test_auto_evidence.py` → **8 passed**
  - 人工审核相关（`test_api_integration.py -k manual_review`）→ **4 passed**
  - revoke/reject 两项 → **2 passed**
  - 非 TikTok fallback 两项 → **2 passed**
- 静态检查：`uv run ruff check --select F401,F821,F841,E9 .` → **All checks passed**；`pnpm lint` → exit 0（仅 2 个既有 warning）；`pnpm exec tsc --noEmit` → exit 0；`pnpm build` → 20/20 页面成功；`git diff --check` → exit 0。
- 三品类/平台回归：t92 报告记录文胸/女裤/男裤、Shopee/Lazada、TikTok TH/US 回归通过；本轮 229 测试覆盖非 TikTok fallback、人工确认撤销只作用于 TikTok、平台规则自动证据与手工证据分支。
- 工作区未 commit，本轮未修改业务代码；仅写入本报告。

## 5. 真实 vs mock 标注

| 项目 | 性质 | 说明 |
|---|---|---|
| 4743 auto-evidence 首次/二次 | **真实** | 真实 Qwen 调用，7.69s / 缓存 0.01s |
| 4743 非 owner 403 | **真实** | 实际用户会话请求 |
| T78 手工撤销/驳回/重确认/导出 200/409/200 | **真实** | 真实 API + DB + manifest |
| T78 自动证据平台 85/IMAGE-005 high | **真实** | t95 备份的自动分析结果（confidence 1.0） |
| 低置信 0.5 | **mock 数据** | 直接改 confidence 模拟低置信，不是模型真实输出 |
| 无 key / 超时 / 后台触发 | **mock/单测** | `test_auto_evidence.py` monkeypatch |
| UI 截图 01–10 | t95 真实联调截图 | 本任务因 T78 被外部重置，未重复逐项点击；代码与 API 已核对 |

## 6. 截图

- `docs/交付文档/screenshots/tiktok-undo-auto/01-auto-evidence-empty.png`
- `docs/交付文档/screenshots/tiktok-undo-auto/02-auto-evidence-extracted.png`（真实 AI 提取、手工 OCR 保留）
- `docs/交付文档/screenshots/tiktok-undo-auto/03-compliance-evidence-badges.png`
- `docs/交付文档/screenshots/tiktok-undo-auto/04-manual-review-confirmed-actions.png`
- `docs/交付文档/screenshots/tiktok-undo-auto/05-manual-revoked-audit.png`
- `docs/交付文档/screenshots/tiktok-undo-auto/06-manual-rejected-audit.png`
- `docs/交付文档/screenshots/tiktok-undo-auto/07-gallery-pending-audit.png`
- `docs/交付文档/screenshots/tiktok-undo-auto/08-copy-confirm-manual-audit.png`
- `docs/交付文档/screenshots/tiktok-undo-auto/09-evidence-stale-after-rerecognize.png`
- `docs/交付文档/screenshots/tiktok-undo-auto/10-auto-evidence-low-confidence.png`

## 7. 限制与数据说明

1. **自动高风险不可人工覆盖（设计如此）**：自动证据 confidence≥0.65 判出的 high 直接阻断导出，人工确认只处理 `manual-only skipped` 项；因此 T78 在保留自动证据时导出 409，手工基线（隐藏自动证据）才能验证 200 链路。报告中两种状态已分别标注。
2. **T78 测试数据被外部进程重置**：验收期间 T78 商品被其他进程改为 `status=recognized`、无图片、mock 8 属性（非本任务操作），导致无法在本轮重新进入第 4 步点击 UI；已恢复 `visual_analysis/ocr_text` 与人工审核状态（IMAGE-005 confirmed、IMAGE-006 rejected 原因“字段与实物不一致”、其余 confirmed），UI 审计证据采用 t95 截图与源码核对。
3. **低置信为模拟数据**：0.5 置信度通过直接修改 `visual_analysis.confidence` 得到，用于验证门禁逻辑，不代表真实模型输出分布。
4. **无 key/超时为单测 mock**：真实 Qwen 调用只验证了成功与缓存路径；失败 502 不写库由 `test_auto_evidence.py` 覆盖。
5. **来源标注**：合规页 `evidence_source` 由前端按商品 `ocr_text/visual_analysis` 推导（接口无逐条来源字段），与 t95 报告一致；阈值 0.65 前后端需保持同步。
6. **老数据**：4743/4744/T78 的验收临时改动已恢复（4743 恢复 `visual_analysis=None/ocr_text=None`；T78 恢复自动证据与人工审核原状态）。

**最终结论：通过（有限制），无阻断问题。**
