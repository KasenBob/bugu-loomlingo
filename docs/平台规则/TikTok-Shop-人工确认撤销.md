# TikTok Shop 后端接入：人工复核确认的撤销/驳回与审计（t93）

> 在 t89 的 `ComplianceManualReview`（表 `compliance_manual_reviews`）基础上，新增撤销/驳回能力与审计字段；不新增规则 id、不改规则内容与平台规则版本（仍为 `tiktok-1.4.0`），不改前端。

## 1. 数据模型与迁移

`ComplianceManualReview` 新增字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `status` | varchar(20) | 取值 `confirmed` / `revoked` / `rejected`；t89 已有，005 里用 `ADD COLUMN IF NOT EXISTS` 再兜底旧库 |
| `revoked_by` | varchar(64) | 最近一次撤销/驳回操作人的显示名快照（与 `confirmed_by` 同风格） |
| `revoked_at` | timestamptz | 最近一次撤销/驳回时间（UTC） |
| `review_note` | varchar(1000) | 撤销/驳回原因 |

迁移文件：[005_add_manual_review_audit.sql](apps/api/migrations/005_add_manual_review_audit.sql)。`init_db()` 也会幂等执行：

```sql
ALTER TABLE compliance_manual_reviews ADD COLUMN IF NOT EXISTS status ...;
ALTER TABLE compliance_manual_reviews ADD COLUMN IF NOT EXISTS revoked_by ...;
ALTER TABLE compliance_manual_reviews ADD COLUMN IF NOT EXISTS revoked_at ...;
ALTER TABLE compliance_manual_reviews ADD COLUMN IF NOT EXISTS review_note ...;
```

`init_db()` 已验证可在已有 004 表上补列成功。

**审计语义**：一条规则在一个生成版本下仍只有一行（`generation_id + rule_id` 唯一）。撤销/驳回不删除行；重新 `confirm` 时只把 `status` 改回 `confirmed` 并更新 `confirmed_by/confirmed_by_id/confirmed_at/note`，**不覆盖** `revoked_by/revoked_at/review_note`，从而保留最近一次撤销/驳回的历史。

## 2. 接口

两个新接口均要求 `admin` / `labeler` / `reviewer` 角色（`require_manual_reviewer`），并沿用 generation 归属校验。

### 2.1 撤销：`POST /api/v1/generations/{generation_id}/manual-reviews/{rule_id}/revoke`

### 2.2 驳回：`POST /api/v1/generations/{generation_id}/manual-reviews/{rule_id}/reject`

请求体（可选，允许空 body）：

```json
{"review_note": "复核发现图片缺失"}
```

- `review_note` 写入 `review_note`；也接受 `note` 作为同义字段（`review_note` 优先）。
- 行为：
  - 把已有记录的状态切到 `revoked` / `rejected`，写 `revoked_by=user.display_name`、`revoked_at=UTC now`、`review_note`；
  - 返回值类型 `ManualReviewOut`，包含 `status`、`revoked_by`、`revoked_at`、`review_note` 及原有确认/字段信息；
  - 没有人工确认记录 → 404「该规则尚无人工复核记录，无法撤销/驳回」；
  - 非 TikTok → 409「只有 TikTok 生成记录需要人工复核」；
  - 重复调用同一动作且状态已一致 → 200 幂等返回当前记录，不刷新 `revoked_at`、不覆盖 `review_note`；
  - 如果记录当前是 `rejected` 再调 `revoke`（或反之），则切换状态并更新审计字段。
- 响应示例（revoke）：

```json
{
  "id": "…",
  "generation_id": "…",
  "rule_id": "TIKTOK-IMAGE-005",
  "fields": ["image.visual_analysis"],
  "note": null,
  "confirmed_by": "管理员",
  "confirmed_by_id": "…",
  "confirmed_at": "2026-12-14T15:00:00+00:00",
  "status": "revoked",
  "revoked_by": "复核员",
  "revoked_at": "2026-12-14T15:05:00+00:00",
  "review_note": "复核发现图片缺失",
  "created_at": "…",
  "updated_at": "…"
}
```

### 2.3 再次确认

沿用现有 `POST /api/v1/generations/{generation_id}/manual-reviews`，请求体 `{"rule_id": "TIKTOK-IMAGE-005", "note": "已补充信息"}`：

- 可以把 `revoked` / `rejected` 覆盖为 `confirmed`（先按现有逻辑重新评估，确认该规则当前仍属于 manual-only skipped）；
- 更新 `confirmed_by/confirmed_by_id/confirmed_at/note`，保留 `revoked_by/revoked_at/review_note` 作为历史。

## 3. 导出闸门与响应

- `evaluate_platform_rules` / `_manual_review_confirmed` / `_manual_review_pending` 已只统计 `status == "confirmed"` 的记录（t89 已有；t93 补充测试覆盖撤销/驳回）。
- 撤销或驳回后，该规则立即重新进入 `manual_review_pending_rule_ids`，`manual_review_confirmed=false`：
  - `POST /generations/{id}/export` → 409，`detail` 仍按 `TIKTOK-…（字段：…）` 列出未确认规则与字段；
  - 再次确认后 → 200，响应头 `X-Manual-Review-Confirmed: true`；
  - manifest / `ComplianceOut` 的 `manual_reviews` 会带每条记录的 `status/revoked_by/revoked_at/review_note`；导出成功时只列 `confirmed` 记录（pending 的 revoked/rejected 记录在 409 时通过合规响应与 GET 查看）。
- 非 TikTok：不读取人工复核、不要求确认；GET 返回 `[]`，调用 revoke/reject 返回 409，不影响通用 8 条与既有导出链路。

## 4. 测试

新增/补充：

- `tests/test_platform_rules.py`
  - `test_platform_gate_manifest_requires_manual_confirmation`：t93 增补 revoked 场景——只认 confirmed，`export_allowed=false`、pending 重新出现，`manual_reviews[0]` 带 `status/revoked_by/review_note`。
- `tests/test_api_integration.py`
  - `test_tiktok_manual_review_revoke_reject_and_reconfirm`：无记录撤销 404 → confirm → export 200 → revoke（reviewer，带 review_note）→ 409 且列出 rule_id/字段 → 重复 revoke 幂等（`revoked_at`/`review_note` 不变）→ 再 confirm → 200 且 manifest 中 `manual_review_confirmed=true`、`manual_reviews[0].revoked_by` 保留 → reject（note）→ 409 → 重复 reject 幂等（labeler 也不覆盖审计）→ 再 confirm → 200；GET 仍只有 1 条记录。
  - `test_manual_review_revoke_reject_non_tiktok_unchanged`：非 TikTok GET 返回 `[]`；revoke/reject 返回 409，不产生副作用。
  - 原有 t89 人工确认、部分确认、blocking skipped、角色、COMPOSITION-003 测试全部保留并通过。

验证命令与结果：

```bash
cd apps/api
uv run pytest -q tests/test_api_integration.py -k 'manual_review or tiktok_export_requires'
# 5 passed（t93 新增 + t89 既有）
uv run pytest -q                     # 221 passed, 2 warnings
uv run python -c 'from app.db import init_db; init_db(); print("init_db ok")'
uv run ruff check app/models.py app/schemas.py app/db.py app/routes.py app/services/platform_rules.py tests/test_platform_rules.py tests/test_api_integration.py --select F,E9,I
git diff --check
```

（ruff 仅检查本次涉及文件的 F/E9/I；历史全仓 lint 不在本次范围。）

## 5. 变更文件

- `apps/api/app/models.py`：`ComplianceManualReview` 新增 `revoked_by/revoked_at/review_note`。
- `apps/api/app/db.py`：`init_db()` 幂等补列。
- `apps/api/migrations/005_add_manual_review_audit.sql`。
- `apps/api/app/schemas.py`：`ManualReviewAction`；`ManualReviewOut` 增加审计字段。
- `apps/api/app/routes.py`：revoke/reject 接口、导出 snapshot 审计字段。
- `apps/api/app/services/platform_rules.py`：`manual_reviews` 序列化增加审计字段（确认判定原本只认 confirmed）。
- `apps/api/tests/test_api_integration.py`、`apps/api/tests/test_platform_rules.py`。
- 本报告。

## 6. 已知边界

- 审计只保留“最近一次撤销/驳回”字段（单行模型）；若需要完整多次操作流水，应另建事件表（本次未做）。
- 撤销/驳回必须已有确认记录；不能对从未确认的规则预先驳回。
- 重新确认后仍保留旧的 `revoked_by/revoked_at/review_note`，前端展示时请结合 `status` 判断当前状态。
