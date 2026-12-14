# TikTok Shop 硬闸门前端接入（t86）

> 范围：仅前端展示与导出交互，不改后端。后端契约来自 t84（`docs/平台规则/TikTok-Shop-硬闸门.md`）。
> 修改文件：`apps/web/src/lib/api.ts`、`apps/web/src/components/product-steps/compliance-step.tsx`、`apps/web/src/components/product-steps/gallery-step.tsx`。

## 1. 目标与结论

TikTok 导出闸门从“平台规则仅作附加提示”升级为“通用 8 条 + 平台规则共同决定能否导出”后，前端做了三件事：

1. **合规页**：平台未通过时，展示会被后端 409 拒绝的具体原因——未通过的平台 `rule_id`（含 level 与说明）、`blocking skipped` 的 `rule_id` 与缺失 `data_id`（字段中文名 + data id），并把“可导出/不可导出/人工复核”状态说清楚。
2. **套图与导出页**：进入第 6 步时按当前 active generation 拉取一次合规结果作为闸门；平台阻断时禁用导出按钮并列出 409 原因；仅人工复核项时允许导出，但展示 warning、`manual_fields`、`manual_review_rule_ids`，导出成功后把 warning 写进页面提示。导出接口若仍返回 409（例如状态过期），展示后端中文 detail。
3. **非 TikTok 平台**（Shopee/Lazada 等）保持原样：不显示 TikTok 闸门区块，不使用平台闸门，导出按钮逻辑与既有行为一致。

## 2. 后端契约（t84）与前端读取方式

合规检查响应新增字段（`ComplianceResult`）：

| 字段 | 含义 |
| --- | --- |
| `platform_skipped` | 平台 skipped 总数 |
| `platform_blocking_skipped` | 会阻断导出的 skipped rule_id 列表（缺数据/未实现） |
| `manual_review_required` | 仅剩人工复核类 skipped |
| `manual_fields` | 需人工确认的字段 data_id |
| `manual_review_rule_ids` | 人工复核对应的 rule_id |
| `manual_review_warning` | 人工复核 warning 文案 |
| `export_allowed` | 最终导出闸门（TikTok 已包含平台规则） |

导出接口 409 的 `detail` 为中文原因拼接（`TikTok 平台合规未通过，禁止导出：…`），其中包含失败平台规则的 `rule_id（level）：message` 与 `blocking skipped` 的 `rule_id：missing_fields`。导出成功时后端还会返回 `X-Compliance-Warning`、`X-Manual-Review-Fields` 响应头；由于后端 CORS 未 `expose_headers`，跨端口前端无法读取这些头，因此导出成功后的 warning 使用进入页面时调用的 `checkCompliance` 结果（同一后端规则、同一 generation）展示，避免依赖不可读的响应头。

## 3. 合规页改动（compliance-step.tsx）

- 平台规则状态与文案改为“参与导出闸门”：
  - 未通过：平台卡显示“未通过”，摘要写明“平台规则未通过 / 阻断 skipped 数”；
  - 仅人工复核：显示“人工复核”，说明“平台自动判定已通过；仅有人工复核项未自动验证，允许导出但需人工确认”；
  - 通用合规卡显示“平台阻断”/“可导出”；通用 8 条与平台规则都通过才允许导出。
- 新增“导出闸门：TikTok 平台规则（t84 硬闸门）”区块（仅 TikTok 平台）：
  - 平台未通过或存在阻断 skipped 时，以红色列表展示：
    - 失败的平台检查：`rule_id（level）：message`（如 `TIKTOK-ORIGIN-001（high）`、`TIKTOK-IMAGE-003（warn）`）；
    - blocking skipped：`rule_id（blocking skipped）：缺少数据 <字段名>（<data_id>）；缺少必需数据：…`；
  - 仅人工复核时以黄色区块展示 `manual_review_warning`、`manual_fields`（中文名 + data_id）、`manual_review_rule_ids`，并明确“人工复核项未自动验证 / 不阻断导出，但需人工确认”；
  - 若平台检查结果缺失，提示“TikTok 平台规则数据未加载，无法完成平台合规检查”，不会误显示为通过。
- 保存文案的条件从“导出闸门通过”改为“通用 8 条通过即可保存”：平台阻断不应阻止用户修正文案并提交，否则用户无法通过修改平台阻断项（如材质、原产地）脱离阻断。
- 重新检查/合并结果时保留后端 `export_allowed`，不因前端派生逻辑覆盖后端最终闸门判定。
- skipped 明细区顶部的说明也按“未判定/不是通过”与“平台仅作附加提示且不影响通用 8 条”的旧文案同步改为硬闸门口径。

## 4. 套图与导出页改动（gallery-step.tsx）

- 对 TikTok 平台的当前 active generation 调用 `checkCompliance` 获取闸门与人工 warning（按 generation id 缓存于组件 state，切换版本或刷新后失效/重拉）。
- 导出按钮：
  - 平台检查加载中、检查失败、平台未通过（`export_allowed === false`）时禁用；
  - 禁用文案显示“平台未通过，无法导出”，并在按钮下方/页面顶部给出明确的 409 原因；
  - 平台阻断时列出失败 rule_id 与 blocking skipped（含缺失 data_id/字段名），说明去向：“回到第 4 步按提示补齐数据或修正平台规则；仅‘人工复核’类不会阻断导出。”
- 仅人工复核：显示黄色 warning 区块（标题“人工复核 warning（不阻断导出，但人工复核项未被自动验证）”、warning 原文、`manual_fields` 中文字段、`manual_review_rule_ids`），导出按钮可用。
- 导出成功：在“素材包已开始下载”提示后追加 `warning：…`（来自合规结果），不让用户误以为人工项被自动验证。
- 导出失败：保留原有 409 中文 detail 展示，并兼容“后端状态比页面新”的情况（例如导出前一刻平台结果变化）。
- 非 TikTok：不请求平台闸门、不显示 TikTok warning/阻断提示、不改变原导出按钮和下载逻辑。

## 5. 实测结果

| 场景 | 结果 |
| --- | --- |
| 4743（男裤，TikTok，通用 100 分） | 平台 79 分未通过；合规页展示 2 项平台失败 + 5 项 blocking skipped；导出页禁用按钮并展示原因；POST export 返回 409，detail 为“TikTok 平台合规未通过，禁止导出：TIKTOK-ORIGIN-001…；TIKTOK-IMAGE-003…；TIKTOK-COMPOSITION-002…” |
| 4733（女裤，TikTok，通用 100 分） | 平台 70 分未通过；展示 2 项平台失败 + 6 项 blocking skipped；导出被 409 阻断 |
| T78 地区数据源-泰国（ccacffc2-e55c-451d-9a45-08fc1074e532，active gen cd4f1d43-1419-4e3b-adc8-c136af8e7929） | 通用 100、平台 100；仅 6 项 manual skipped（`manual_fields`: image.visual_analysis、store.contact_links、store.name）；合规页与导出页均显示人工 warning；导出按钮可用；点击下载成功，页面显示“素材包已开始下载。warning：人工复核项未自动验证：…”；接口 200（1,162,056 bytes），响应头 `x-compliance-warning: manual-review-required`、`x-manual-review-fields: image.visual_analysis,store.contact_links,store.name` |
| Shopee 产品（a756fcad-dd48-4f5b-98dc-67b94b8034ef） | 合规页无“导出闸门：TikTok”区块、无人工 warning；gallery 无 TikTok 提示、下载按钮正常可用 |

> 说明：首次直接 curl 4743 导出时返回 409“当前合规分 94，需 100 分才能导出”，是当时该 generation 落库的 compliance_score 尚未刷新为 100；在页面/接口重新执行合规检查（score 100）后再次导出，返回 409 且 detail 为 TikTok 平台阻断原因，与页面展示一致。前端在合规页重新检查后会合并最新结果，导出页每次进入按 active generation 重新拉取，不缓存旧分数。

## 6. 验证命令

- `cd apps/web && npx tsc --noEmit`：通过
- `cd apps/web && pnpm lint`：通过
- `cd apps/web && rm -rf .next && pnpm build`：通过
- `git diff --check`：通过（exit 0）
- 接口核验：
  - 4743 `POST /api/v1/generations/023cf01c-292b-4041-b3a1-b7fd0af24ea9/export` → 409，detail 含 `TikTok 平台合规未通过，禁止导出：TIKTOK-ORIGIN-001…`
  - T78 `POST /api/v1/generations/cd4f1d43-1419-4e3b-adc8-c136af8e7929/export` → 200，带 `x-compliance-warning`、`x-manual-review-fields`

## 7. 截图（docs/交付文档/screenshots/tiktok-gate/）

- `01-4743-compliance-blocked.png`：4743 合规页顶部，通用 100 / 平台 79 未通过
- `02-4743-gate-reasons.png`：4743 导出闸门原因（rule_id、缺失字段/data_id、blocking skipped）与人工 warning
- `03-4743-gallery-blocked.png`：4743 套图页导出按钮禁用、409 原因与解决办法
- `04-4733-compliance-blocked.png`：4733 合规页顶部，平台阻断
- `05-4733-gate-reasons.png`：4733 导出闸门原因
- `06-t78-manual-only-top.png`：T78 通用/平台均 100、仅人工复核，显示可导出但需人工确认
- `07-t78-manual-warning.png`：T78 warning、manual_fields、manual_review_rule_ids
- `08-t78-gallery-manual-warning.png`：T78 套图页人工 warning 与可用导出按钮
- `09-t78-export-success-warning.png`：T78 导出成功提示（含 warning）
- `10-shopee-unchanged.png`：Shopee 套图页保持原样
- `11-shopee-compliance-unchanged.png`：Shopee 合规页保持原样

## 8. 未改动与已知边界

- 未改后端代码；未改通用 8 条规则及现有导出闸门的后端判定。
- 平台硬闸门仅在 TikTok 平台启用；其他平台维持“仅通用 8 条决定导出”的既有逻辑。
- 视觉分析、自动 OCR、店铺联系方式、历史价/市场参考价/活动记录、COMPOSITION-003 的 skipped 分类与展示沿用 t81 后端结果；前端仅按契约展示，不自行推断通过。
- 4743/4733 的阻断状态来自测试数据当前缺失字段；补齐数据后需重新生成/检查文案，平台规则才会重新评估（页面已有提示）。
