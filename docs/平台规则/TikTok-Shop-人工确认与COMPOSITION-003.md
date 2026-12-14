# TikTok Shop 后端接入：人工复核确认与 COMPOSITION-003（t89）

> 规则版本：`schema_version = 1.4.0`（运行时由 JSON 派生为 `tiktok-1.4.0`；上一版为 t88 的 1.3.0）。
> 平台层仍为 advisory，不新增硬闸门；**导出**沿用 t84/t76 的规则：平台 blocking skipped / warn / high 仍 409；新增的唯一限制是“manual-only skipped 必须人工确认”。

## 1. 人工复核确认

### 1.1 数据模型与迁移

新增 `ComplianceManualReview`（表 `compliance_manual_reviews`）：

| 字段 | 说明 |
| --- | --- |
| `id` | varchar(36) 主键 |
| `generation_id` | FK → generations.id，`ON DELETE CASCADE` |
| `rule_id` | 规则 id，如 `TIKTOK-IMAGE-005` |
| `fields` | JSONB 数组，承载被确认的 data id/字段（默认取 `rules_skipped_details[].missing_fields`） |
| `note` | 复核备注，最长 1000 字 |
| `confirmed_by` / `confirmed_by_id` | 确认人显示名快照 / users.id（删除用户时 SET NULL） |
| `confirmed_at` | 确认时间（UTC） |
| `status` | 目前只接受 `confirmed` |
| `created_at` / `updated_at` | 审计时间 |

唯一约束 `(generation_id, rule_id)`，同一规则重复确认只更新原记录。迁移文件：[004_add_compliance_manual_reviews.sql](apps/api/migrations/004_add_compliance_manual_reviews.sql)。旧库执行该 SQL 或启动 `init_db()` 都会补建表（`Base.metadata.create_all` 只补缺失表）。

### 1.2 接口

- `GET /api/v1/generations/{generation_id}/manual-reviews`
  - 登录用户且通过 generation 归属校验即可读；按 `rule_id` 排序。
  - 404：生成记录不存在；403：无权访问他人记录。
- `POST /api/v1/generations/{generation_id}/manual-reviews`
  - 角色：`admin` / `labeler` / `reviewer`（与标注复核一致；普通 `user` 无权限）。
  - 请求体：
    ```json
    {"rule_id": "TIKTOK-IMAGE-005", "fields": ["image.visual_analysis"], "note": "已查看原图", "status": "confirmed"}
    ```
    `fields` 可省略，省略时自动取该规则 `rules_skipped_details` 的 `missing_fields`/`manual_fields`；`status` 可省略，默认 `confirmed`。
  - 幂等 upsert：同 `generation_id + rule_id` 重复提交覆盖 `fields/note/confirmed_by/confirmed_at`，不新增行。
  - 409：
    - 非 TikTok 生成记录；
    - 当前没有 manual-only skipped；
    - `rule_id` 不在 `manual_review_rule_ids`（包括 blocking skipped，不能靠人工确认洗白）；
  - 404：生成记录不存在。

服务端每次 POST 都重新调用 `evaluate_platform_rules(generation)` 校验 `rule_id` 是否属于 manual-only 列表，**不信任客户端传的“已确认”**。

### 1.3 硬闸门与响应

- 规则评估结果新增：
  - `manual_reviews`：已确认记录（id/rule_id/fields/note/confirmed_by/confirmed_at/status）；
  - `manual_review_confirmed`：所有 manual-only 规则是否都有 confirmed 记录；
  - `manual_review_pending_rule_ids`：尚未确认的 manual-only rule_id 列表；
  - 原有 `manual_review_rule_ids` / `manual_fields` / `manual_review_warning` 保留。
- 合规响应（`ComplianceOut`）与导出 `manifest.json` 都带以上字段；合规评分不因人工确认改变（人工确认不是 pass，只是放行依据）。
- 导出 `POST /generations/{id}/export`：
  1. 规则层不通过（warn/high/blocking skipped/market 未选）→ 409，保持原来的 `TikTok 平台合规未通过` 等原因；
  2. 仅 manual-only skipped 但存在未确认项 → 409，`detail` 列出每个未确认 `rule_id` 与字段，如 `TIKTOK-IMAGE-005（字段：image.visual_analysis）`；
  3. 全部确认且平台规则通过 → 200；响应头 `X-Compliance-Warning: manual-review-required`、`X-Manual-Review-Fields`、`X-Manual-Review-Confirmed: true`；manifest 内 `manual_review_confirmed=true`、`manual_reviews` 含确认记录。
- 导出闸门的人工确认状态**以数据库记录为准**：路由先从 `compliance_manual_reviews` 读取并挂到临时 snapshot，再强制重算 `manual_review_confirmed` / `manual_review_pending_rule_ids` / `manual_reviews`，即使测试替身或缓存报告带有旧值也不会误放行。
- 非 TikTok 平台：不查询/不要求人工确认，`manual_reviews=[]`、`manual_review_confirmed=true`，通用 8 条与导出逻辑不变。

## 2. COMPOSITION-003（composition_layers）

规则：`TIKTOK-COMPOSITION-003`（warn，US 适用，`requires_data`：`content.fabric`、`product.attributes`；缺数据按 skipped，不伪造 pass）。

判断顺序：

1. 组合 `content.fabric` 与 `product.attributes` 中的文本；都为空 → 返回 `None`，由 missing-data policy 记 skipped。
2. 已分层/已区分主次 → **pass**：
   - 文本包含分层标签之一：`shell / outer / lining / interior / filling / padding / 面料 / 外层 / 里料 / 内衬 / 填充 / 夹层`；
   - 或包含主/次成分标签：`primary / main / secondary / 主成分 / 主要成分 / 次成分 / 次要成分`；
   - 或列出至少两个百分比比例（如 `95% cotton, 5% elastane`），视为已区分主次。
3. 识别到至少两种材质名称（棉/涤纶/氨纶/锦纶/莫代尔/...；中文或英文）但无上述分层/主次/比例标记 → **warn**，message 提示“多种材质未分层/未区分主次”，suggestion 给出可执行写法（如“面料：95% 棉、5% 氨纶；里料：100% 涤纶”）。
4. 少于两种材质（如 `100% cotton`、单一面料）→ **pass**，避免单材质误报。

注意：文本为空是“缺数据”，不是 pass；`rules_skipped_details` 会带 `rule_id/missing_fields/data_id/中文原因`。

## 3. 测试

新增/更新：

- `tests/test_platform_rules.py`
  - `test_platform_gate_manifest_requires_manual_confirmation`：未确认 export_allowed=false、pending 列规则；挂 confirmed 记录后 true、manual_reviews 带记录。
  - `test_composition_003_single_material_does_not_false_positive`
  - `test_composition_003_multi_material_unlayered_warns`
  - `test_composition_003_layered_or_primary_secondary_passes`
  - `test_composition_003_attributes_layer_labels_count`
  - `test_composition_003_missing_fabric_is_skipped_not_pass`
- `tests/test_api_integration.py`
  - `test_tiktok_export_requires_manual_confirmation`：未确认 409（含 rule_id/fields，不写文件）；POST 确认（默认 fields）；导出 200，headers/manifest 标记正确。
  - `test_tiktok_manual_review_partial_and_blocking_skipped`：两条 manual-only 只确认一条仍 409；upsert 不增行；全部确认后 200；换成 blocking skipped 仍 409。
  - `test_tiktok_manual_review_roles_and_invalid_rule`：reviewer/labeler 可写；blocking rule 不能人工确认。
- 原有测试：更新 manual-only 放行口径；非 TikTok、通用 8 条、单条重检、生成/确认/套图/导出用例全部保留。

验证命令与结果：

```bash
cd apps/api
uv run pytest -q tests/test_platform_rules.py                 # 28 passed
uv run pytest -q tests/test_api_integration.py -k 'tiktok_export or manual_review'  # 6 passed
uv run pytest -q                                             # 218 passed, 2 warnings
uv run python -c "from app.db import init_db; init_db()"      # 新表初始化成功
uv run ruff check app/services/platform_rules.py app/routes.py app/services/export.py app/models.py app/schemas.py tests/test_platform_rules.py tests/test_api_integration.py --select F,E9,I
git diff --check
```

（ruff 仅检查本次涉及文件的 F/E9/I 规则，均通过；仓库其他历史 lint 不在本次范围。）

## 4. 变更文件

- `apps/api/app/models.py`：`ComplianceManualReview` + Generation 关系。
- `apps/api/migrations/004_add_compliance_manual_reviews.sql`。
- `apps/api/app/schemas.py`：`ManualReviewCreate` / `ManualReviewOut`；`ComplianceOut` 新增字段。
- `apps/api/app/services/platform_rules.py`：人工确认聚合、导出判定、COMPOSITION-003。
- `apps/api/app/routes.py`：GET/POST manual-reviews、导出硬闸门与响应头/manifest 数据。
- `apps/api/app/services/export.py`：manifest 写入人工确认字段。
- `docs/平台规则/tiktok.rules.json`、`apps/api/app/data/platform_rules/tiktok.rules.json`：版本 1.4.0、COMPOSITION-003 note/evaluator。
- `apps/api/tests/test_platform_rules.py`、`apps/api/tests/test_api_integration.py`。
- 本报告。

## 5. 已知边界

- 人工确认只豁免 **manual-only skipped**；blocking skipped、warn/high 不能通过确认绕过。
- 目前只支持确认，不提供撤销/驳回接口；如需撤销可后续增加 `DELETE` 或状态字段。
- 人工复核记录不修改规则评分与 checks 级别，保证审计上“人工确认”和“规则通过”分开。
- COMPOSITION-003 是 US 规则；其他地区 `rules_not_applicable` 不计分。
- `market_region=US` 之外（如 TH/MY）不会运行 COMPOSITION-003，这是 t75 地区矩阵的既定行为。
