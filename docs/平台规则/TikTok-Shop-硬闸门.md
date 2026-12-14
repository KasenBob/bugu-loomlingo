# TikTok Shop 平台合规硬闸门（t84）

日期：2026-12-14
范围：apps/api 合规评估、导出接口、导出 manifest、ComplianceOut、测试。平台层仍为 advisory 数据源，但导出动作对 TikTok 增加硬闸门；Shopee/Lazada 仍使用通用 8 类规则。

## 一、口径

TikTok 生成记录导出必须同时满足：

1. 通用 8 条规则（`check_listing`）全部 `pass`、`export_allowed=true`、`score=100`；
2. 平台层 `platform_checks` 没有 `warn` / `high`；
3. `rules_skipped` 中没有“缺数据（可补）”或“未实现”类 skipped。

例外（按 captain 2026-12-14 口径）：

- 仅“人工复核”类 skipped（例如 `image.visual_analysis`、`store.name`、`brand.authorized`、`image.ocr_text`，字段明确为人工未提供）时允许导出；
- 但响应仍返回 `manual_review_required=true`、`manual_fields`、`manual_review_rule_ids`、`manual_review_warning`；
- 导出 ZIP 的 `manifest.json` 写入同一份人工复核 warning，并加响应头 `X-Compliance-Warning: manual-review-required`、`X-Manual-Review-Fields`；
- 不把这部分伪装成“平台审核通过”，也不在没有人工确认入口时把所有产品一刀切 409。

分类逻辑（`platform_rules.py`）：

- `manual_skipped`：`reason=missing_data` 且所有 `missing_fields` 都在该条 `manual_fields` 内；
- 其余 skipped（含 `rule_not_implemented`、人工字段与可补字段混合缺失）进入 `platform_blocking_skipped`，阻断导出；
- `platform_export_allowed = 无 warn/high 且无 blocking_skipped`。

## 二、响应字段

`ComplianceOut` / 合规接口新增：

- `platform_skipped`：平台 skipped 数量；
- `manual_review_required`、`manual_fields`、`manual_review_rule_ids`、`manual_review_warning`；
- `platform_blocking_skipped`：阻断导出的 skipped rule_id 列表。

`attach_platform_fields` 对 TikTok 将平台硬闸门合并进通用 `export_allowed`：
`export_allowed = 通用 export_allowed && platform_export_allowed`。
非 TikTok 平台不改变通用 `export_allowed`，并补齐上述默认字段。

## 三、导出接口

`POST /api/v1/generations/{id}/export`：

- 先校验确认、active、100 分、通用 8 条全 pass；
- TikTok 再调用 `evaluate_platform_rules(snapshot)`；
- 不通过时返回 409，`detail` 以“TikTok 平台合规未通过，禁止导出：”开头，列出命中的 warn/high 规则、`rule_id`、原因、缺失 data_id；不生成临时 ZIP；
- 通过时（无 skipped 全 pass，或仅 manual skipped）生成 ZIP；manifest 的 `compliance` 增加 `platform`、`platform_score`、`platform_export_allowed`、`platform_skipped`、`manual_review_*`、`rules_skipped`；
- 平台规则加载失败 (`platform_fallback`) 也按不通过处理。

## 四、真实样例（当前规则版本 tiktok-1.2.0）

以数据库现存 `IMG_4743`、`IMG_4733` 的最新生成记录评估，通用 8 条均 100 分，但平台硬闸门均为 409：

| 商品 | 通用分 | 平台分 | 平台命中 | 阻断 skipped（节选） | 人工复核字段 |
| --- | --- | --- | --- | --- | --- |
| IMG_4743 | 100 | 79 | `TIKTOK-ORIGIN-001 high`、`TIKTOK-IMAGE-003 warn` | `TIKTOK-COMPOSITION-002/003`、`TIKTOK-ORIGIN-002`、`TIKTOK-IMAGE-001`、`TIKTOK-PROMO-002` | visual_analysis、ocr_text、store.*、brand.authorized、authorization_documents |
| IMG_4733 | 100 | 70 | `TIKTOK-ORIGIN-001 high`、`TIKTOK-IP-003 high` | `TIKTOK-COMPOSITION-002/003`、`TIKTOK-ORIGIN-002`、`TIKTOK-IMAGE-001/003`、`TIKTOK-PROMO-002` | visual_analysis、ocr_text、store.*、brand.* 等 |

原因说明：当前规则表仍包含尚未实现的规则类型（如 `TIKTOK-COMPOSITION-003`），以及需要商品补录的字段（材质、原产国、进口字段、价格/币种/运费等）；这属于“未实现/缺数据”阻断，不是系统误判。若后续在商品里补录对应字段、或实现对应规则，平台分与 skipped 会自动变化；仅人工字段仍保留 warning，不会静默通过。

## 五、变更文件

- `apps/api/app/services/platform_rules.py`：skipped 分类、manual 放行/阻断、warning 字段、`platform_export_allowed`、`attach_platform_fields` 合并 `export_allowed`；
- `apps/api/app/routes.py`：导出 TikTok 硬闸门、409 详情、manifest 需要的平台字段、manual warning 响应头；
- `apps/api/app/services/export.py`：manifest 写入平台/人工复核信息；
- `apps/api/app/schemas.py`：`ComplianceOut` 新增字段与注释；
- `apps/api/tests/test_platform_rules.py`、`test_api_integration.py`：新增/适配硬闸门测试；`test_compliance_llm.py`、`test_men_panty.py`、`test_women_panty.py` 中仅验证通用 8 条的用例改为 Shopee，避免与 TikTok 平台硬闸门混杂。

## 六、验证

```bash
cd apps/api
uv run pytest -q
# 204 passed, 2 warnings
```

新增覆盖：

- TikTok 平台 warn/high → 409，无 ZIP、无文件写入；
- 缺数据/未实现 skipped → 409，detail 带规则与缺失 data_id；
- 仅 manual skipped → 200，manifest/响应带 `manual_review_required` 与 warning；
- 无 skipped 全 pass → 200；
- `attach_platform_fields` 在缺数据时把通用 `export_allowed` 置 false，仅 manual skipped 时保留 true 并带 warning。

## 七、未做/边界

- 未切前端（按分工由前端任务展示 `manual_review_required`/`manual_fields`；响应字段已稳定）；
- 未实现新的平台规则类型（`COMPOSITION-003` 等仍按未实现 skipped 阻断）；
- 未提供人工确认入口；按本任务口径，仅有 manual skipped 时允许带 warning 导出；
- 单条平台规则重检接口仍保持原 `skipped=true` 语义，不参与整单硬闸门。
