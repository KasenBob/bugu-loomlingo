# TikTok Shop 平台硬闸门最终验收（t87）

日期：2026-12-14  
范围：验收 t84（后端硬闸门）与 t86（前端闸门展示）；只验收，不改业务代码。  
结论：**通过（有限制）**。硬闸门核心逻辑、API/前端提示、manual-only warning、非 TikTok 回归与三品类均通过；**当前真实商品无法达到 skipped=0 全 pass**（视觉分析与 `COMPOSITION-003` 尚未实现），该 200 分支由测试覆盖。未覆盖限制见第 8 节。

## 1. 验收环境与样本

- 后端 8000 与前端 3000 已重启，加载当前工作区代码；规则版本 `tiktok-1.2.0-2026-12-14`。
- 样本：
  - `IMG_4743`（男裤，TikTok，通用 100，平台 79）：产品 `4e96043c-c4f8-4264-bd83-7a15bb706fbd`，active generation `023cf01c-292b-4041-b3a1-b7fd0af24ea9`。
  - `IMG_4733`（女裤，TikTok，通用 100，平台 70）：产品 `9335df88-6b37-4743-811e-bfa56bd1bf06`，active generation `90775ef6-6734-4252-8bfa-328cb8c20fc5`。另有 Lazada 商品 `b3a157e3-...`（用于非 TikTok 回归）。
  - `T78地区数据源-泰国`（仅 manual skipped）：产品 `ccacffc2-e55c-451d-9a45-08fc1074e532`，generation `cd4f1d43-1419-4e3b-adc8-c136af8e7929`。
  - `IMG_4744`（男裤，通用 85，TikTok）：预期 409。
  - Shopee `IMG_4654`（`a756fcad-...`）与 Lazada `IMG_4734`（`1f8d2364-...`）：非 TikTok 回归。
  - `P0 文胸 E2E`：文胸品类回归；`IMG_4733`、`IMG_4743` 覆盖女裤/男裤。

## 2. 通用 100 + 平台未通过：409

### IMG_4743（TikTok，平台 79）

`POST /api/v1/generations/023cf01c-292b-4041-b3a1-b7fd0af24ea9/export` → **409**，无 ZIP；detail 以 `TikTok 平台合规未通过，禁止导出：` 开头：

- 平台规则命中：`TIKTOK-ORIGIN-001（high）`、`TIKTOK-IMAGE-003（warn）`。
- blocking skipped（5 项）：
  - `TIKTOK-COMPOSITION-002`：缺 `product.attributes.material`
  - `TIKTOK-COMPOSITION-003`：规则未实现
  - `TIKTOK-ORIGIN-002`：缺 `product.attributes.origin_country`、`product.attributes.imported_goods`
  - `TIKTOK-IMAGE-001`：缺 `image.width`、`image.height`（旧图）
  - `TIKTOK-PROMO-002`：缺 `pricing.currency/list_price/sale_price/shipping_fee/tax`
- 另有 10 项人工复核项，前端在 warning 中列出 `image.visual_analysis`、`image.ocr_text`、`store.name/contact_links`、`brand.authorized`、`authorization_documents` 等；不是通过。
- 该商品当前为 13 张 QA 图片（历史数据），因此 `TIKTOK-IMAGE-003` warn；与闸门逻辑无关。

### IMG_4733（TikTok，平台 70）

`POST /api/v1/generations/90775ef6-6734-4252-8bfa-328cb8c20fc5/export` → **409**，无 ZIP：

- 平台规则命中：`TIKTOK-ORIGIN-001（high）`、`TIKTOK-IP-003（high）`。
- blocking skipped（6 项）：`TIKTOK-COMPOSITION-002`、`TIKTOK-COMPOSITION-003`、`TIKTOK-ORIGIN-002`、`TIKTOK-IMAGE-001`、`TIKTOK-IMAGE-003`、`TIKTOK-PROMO-002`（缺 `product.attributes.material`、`origin_country/imported_goods`、`image.width/height`、`pricing.*` 等）。
- detail 同样逐项带 `rule_id` 与缺失 data_id。

### IMG_4744（通用 85）

`export` → **409**，`detail = "当前合规分 85，需 100 分才能导出"`；属于通用闸门预期，不是平台误判。

### 前端显示（4743）

- 合规页显示“TikTok Shop 平台规则（参与导出闸门）未通过 79 分”，导出闸门列出 `TIKTOK-ORIGIN-001（high）`、`TIKTOK-IMAGE-003（warn）` 及 5 项 blocking skipped 的 rule_id + 缺失 data_id；按钮/导出不可用。
- 第 6 步显示“平台未通过，无法导出”，并复述相同原因；没有把 409 伪装成网络错误。
- 截图：[01-4743-compliance-blocked.png](<../交付文档/screenshots/tiktok-gate/01-4743-compliance-blocked.png>)、[02-4743-gate-reasons.png](<../交付文档/screenshots/tiktok-gate/02-4743-gate-reasons.png>)、[03-4743-gallery-blocked.png](<../交付文档/screenshots/tiktok-gate/03-4743-gallery-blocked.png>)，本轮复验截图 [t87-01-4743-compliance.png](<../交付文档/screenshots/tiktok-gate/t87-01-4743-compliance.png>)、[t87-02-4743-gallery-blocked.png](<../交付文档/screenshots/tiktok-gate/t87-02-4743-gallery-blocked.png>)。

## 3. 仅 manual skipped：200 + warning

样本 `T78`（TH，平台 100，平台 skipped 6，全部为人工复核）：

- `export` → **200**，1,162,055 bytes；响应头：
  - `X-Compliance-Warning: manual-review-required`
  - `X-Manual-Review-Fields: image.visual_analysis,store.contact_links,store.name`
- ZIP `manifest.json` 的 `compliance`：
  - `score: 100`、`export_allowed: true`
  - `platform: tiktok`、`platform_score: 100`、`platform_export_allowed: true`、`platform_skipped: 6`
  - `manual_review_required: true`
  - `manual_fields: ["image.visual_analysis","store.contact_links","store.name"]`
  - `manual_review_rule_ids: [TIKTOK-IMAGE-005, IMAGE-006, IMAGE-007, IMAGE-008, IP-001, IP-003]`
  - `manual_review_warning` 明确“人工复核项未自动验证……导出仅代表通用 8 条与平台可自动判定规则通过”
  - `rules_skipped` 同步 6 项。
- 前端第 6 步显示人工复核 warning、`manual_fields` 中文/字段名、`manual_review_rule_ids`，`下载素材包` 可用；截图 [06-t78-manual-only-top.png](<../交付文档/screenshots/tiktok-gate/06-t78-manual-only-top.png>)、[07-t78-manual-warning.png](<../交付文档/screenshots/tiktok-gate/07-t78-manual-warning.png>)、[08-t78-gallery-manual-warning.png](<../交付文档/screenshots/tiktok-gate/08-t78-gallery-manual-warning.png>)、[09-t78-export-success-warning.png](<../交付文档/screenshots/tiktok-gate/09-t78-export-success-warning.png>)，本轮复验 [t87-03-t78-manual-warning.png](<../交付文档/screenshots/tiktok-gate/t87-03-t78-manual-warning.png>)。

> T78 当前仅 1 张 QA 图片（历史清理后状态）；其平台 100 与 6 项 manual 仅用于验证 manual 放行语义，不作为 20 张上限或三品类主图样本。

## 4. 缺数据 / 未实现 skipped 与无 skipped 分支

- 缺数据/未实现：4743、4733 的 409 已包含 `TIKTOK-COMPOSITION-002`（缺 material）、`TIKTOK-COMPOSITION-003`（未实现）、`ORIGIN-002`、`IMAGE-001`、`PROMO-002` 等；无 ZIP 落盘（`_storage_snapshot()` 断言，导出前抛 409）。
- 无 skipped 全 pass → 200：由 `test_tiktok_export_allows_clean_platform_report_without_skipped` 覆盖（monkeypatch 平台报告为全 pass、`platform_skipped=0`）；响应 200、manifest `platform_export_allowed=true`、无 `X-Compliance-Warning`。本轮 `pytest -k tiktok_export` 4 passed。
- **限制**：当前真实商品无法达到 skipped=0——`TIKTOK-IMAGE-005..008`、`TIKTOK-IP-001` 依赖的视觉分析未实现，`TIKTOK-COMPOSITION-003` 未实现；T78 只能做到 manual-only 200。若开 A 要求真实商品“全自动 skipped=0”，当前不满足。

## 5. 非 TikTok 回归（Shopee/Lazada）

| 样本 | 平台 | export | 结果 |
|---|---|---|---|
| IMG_4733 Lazada (`b3a157e3-...`, gid `0cad3ecc-...`) | lazada | POST | **200**，约 15.2 MB，无 `X-Compliance-Warning` |
| IMG_4734 Lazada (`1f8d2364-...`, gid `27246fa4-...`) | lazada | POST | **200**，6,131,018 bytes，无 warning |
| IMG_4654 Shopee (`a756fcad-...`, gid `18b63772-...`) | shopee | POST | **200**，1,834,787 bytes，无 warning |

- 非 TikTok 仍只走通用 8 条，不调用平台规则、不新增 `manual_review_*` 阻断；截图 [10-shopee-unchanged.png](<../交付文档/screenshots/tiktok-gate/10-shopee-unchanged.png>)、[11-shopee-compliance-unchanged.png](<../交付文档/screenshots/tiktok-gate/11-shopee-compliance-unchanged.png>)。

## 6. 三品类、通用 8 条、20 张上限、长图/导出

- 通用 8 条仍输出且未变；文胸 `P0 文胸 E2E` 通用 100，TikTok export 409（平台未通过，属硬闸门预期，不是通用回归）。
- 男裤 4743、女裤 4733 通用 100，TikTok export 409（平台阻断）；4744 通用 85 预期 409。
- 长图接口全部 200：
  - 4743：1200×17630（16,795,697 bytes）
  - 4733：1200×12800（7,209,855 bytes）
  - 文胸 P0：1200×11191（5,703,428 bytes）
- 20 张上限：`test_image_set_generate_enforces_twenty_image_capacity` 通过（15+5=20 允许；16+5=21 在调用模型前 400）。
- 本轮 `pytest -k tiktok_export` 4 passed；`test_tiktok_export_blocks_missing_data_or_unimplemented`、clean 200、manual 200 均通过。

## 7. 自动化与静态检查

| 命令 | 结果 |
|---|---|
| `cd apps/api && uv run pytest -q` | **204 passed**, 2 warnings in 27.93s |
| `cd apps/api && uv run ruff check --select F401,F821,F841,E9 .` | All checks passed |
| `cd apps/web && pnpm lint` | 0 errors |
| `cd apps/web && pnpm exec tsc --noEmit` | 0 errors |
| `cd apps/web && pnpm build` | 成功 |
| `git diff --check` | 0 |

## 8. 未覆盖/限制清单

1. **真实 skipped=0 不可达**：视觉分析（`image.visual_analysis`、`video.visual_analysis`）、OCR、店铺/联系方式、授权文档等仍人工/未实现；`TIKTOK-COMPOSITION-003` 未实现。clean 200 分支只由单元测试 mock 报告覆盖；真实 200 仅 manual-only（T78）。
2. **人工复核没有独立确认入口**：按 t84 口径，manual-only 直接允许导出并带 warning；未提供“人工已确认”按钮/审计字段；导出不代表人工已核对。
3. **视觉/OCR 仍无法自动**：`TIKTOK-IMAGE-005..008`、`CLAIM-EFFICACY-001/003`、`ABSOLUTE-001`、`IP-001` 等需要人工复核。
4. **未实现规则**：`TIKTOK-COMPOSITION-003` 始终以“未实现”skipped 阻断任何 TikTok 导出（除非未来实现或规则调整）。
5. **地区差异与 pending**：TH 部分规则时效、MY 视频大小、视频视觉等仍按规则表待确认；US/ID 结果差异来自数据与地区规则，不是统一通过。
6. **前端未覆盖真实 409 弹出**：4743 第 6 步导出按钮被禁用并展示原因，故未实际点击 409 后的 toast；409 中文 detail 已由后端 API 与测试验证；t86 的导出失败截图可补充。
7. **QA 数据残留**：4743 当前 13 张 QA 图片、T78 仅 1 张图；不影响闸门结论，但不宜作为商品上架数据。
8. **规则版本/来源**：平台规则来源与地区差异不在本次硬闸门验收范围内，详见 t75/t76/t83 报告。

## 9. 结论

**通过（有限制）**：TikTok 硬闸门在后端导出、前端展示、manual warning、manifest、非 TikTok 回归与三品类通用链路均按 t84/t86 方案工作；4743/4733 通用 100 但平台未通过均被 409 拦截并给 rule_id/缺失字段，4744 85 分 409，T78 仅 manual skipped 时 200+warning。

**限制**：真实商品无法达到 skipped=0（视觉/OCR/未实现规则）；manual-only 放行是带 warning 的例外，不是平台审核通过；若开 A 要求全自动 skipped=0 或人工确认留痕，需继续补齐规则与人工确认流程。
