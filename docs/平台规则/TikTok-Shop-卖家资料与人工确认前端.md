# TikTok Shop 卖家资料与人工确认 — 前端接入（t90）

依赖：t88（卖家/价格/原产国等字段）、t89（人工复核接口与导出闸门）。
范围：只改前端（`apps/web/src`）与测试文档/截图；未改后端、未 commit。

## 一、实现内容

### 1. 新建样衣：卖家资料与平台数据输入

文件：`apps/web/src/components/new-product-upload.tsx`、`apps/web/src/lib/api.ts`

- `ProductCreateInput` / `Product` 增加 t88 字段：`contact_name/contact_phone/contact_email/contact_address/response_time`、`origin_country`、`imported_goods`、`price_history`、`market_reference_price`、`activity_record`。
- 新建表单的“平台数据源（可选）”按 t88 契约补齐输入：
  - 卖家联系信息：联系人、联系电话、联系邮箱、响应时效、联系地址；
  - 原产国 / 进口商品（`Yes` / `No`，空=未提供）；
  - 价格历史（每行 `YYYY-MM-DD,价格`）、市场参考价、活动记录 JSON；
  - 原有价格/币种、认证/资质、品牌授权、OCR/图片文字保留。
- 空值不提交（`undefined`），不会被当作“已填写”；全部留空仍可创建并走流程，合规页按 missing 数据展示。
- 新增 `updateProduct(productId, patch)` 调用 `PATCH /api/v1/products/{id}`，供第 2 步补录资料。
- 新建页底部与合规页数据来源说明同步更新：卖家资料/价格历史/市场参考价/活动记录随新建表单提交，属性来自第 2 步，图片宽高服务端自动写入；空值仍按“未提供/未判定”展示，不影响通用 8 条与流程推进。

### 2. 第 2 步：卖家资料卡（可编辑补录）

文件：`apps/web/src/components/product-steps/seller-profile-card.tsx`、`recognize-attributes-step.tsx`

- 属性确认页新增“卖家资料（随 listing / 素材包导出）”，展示并允许编辑 8 个 t88 字段；缺失显示“未提供”。
- 保存调用 `PATCH /products/{id}`，仅提交有变化的字段；保存成功更新 `product` 并提示“已保存”，失败展示后端中文错误；不要求填满才可继续。
- `recognize-attributes-step.tsx` 接收 `onProductUpdated` 回调，从父页回写 product，避免下一次刷新前读到旧资料。

### 3. 第 4 步：人工复核确认面板 + 导出闸门

文件：`apps/web/src/components/product-steps/manual-review-panel.tsx`、`compliance-step.tsx`、`lib/api.ts`

- `ComplianceResult` 增加 t89 字段：`manual_reviews`、`manual_review_confirmed`、`manual_review_pending_rule_ids`、`platform_error`、`market_region_required`。
- 新增 `listManualReviews(generationId)` / `createManualReview(generationId, { rule_id, fields, note })`。
- 人工确认面板只列出 **当前** `manual_review_rule_ids` 中、且 `rules_skipped_details` 明确定位为 manual-only（`missing_fields` 全部属于 `manual_fields`）的规则：
  - 每条规则显示 rule_id、缺失字段、缺失数据说明；勾选“我已人工核对上述字段”后点击“保存人工确认”；
  - 面板明确说明：确认仅代表人工已核对、允许导出并附带 warning，**不代表规则自动通过，也不改变合规分**；缺数据/未实现类 skipped 不能在这里确认；
  - 已确认规则显示确认人、确认时间、确认字段、备注；未全部确认时显示待确认数量/rule_id 并提示导出仍会被 409 拒绝；
  - 保存成功后**重新调用 `checkCompliance`**，以服务端重算结果更新 `manual_review_confirmed`、pending、导出闸门与 warning（页面不本地推断通过）。
  - 仅 admin/labeler/reviewer 可确认（沿用 `useAuth` 的 `canReview`），其他角色只读提示。
- 合规结论卡与导出闸门区更新为 t84+t89 语义：
  - 平台规则“参与导出闸门”；未通过/阻断 skipped 时显示命中 `rule_id`、级别、message、缺失 data_id/字段与 suggestion；
  - 平台自动规则通过但仅剩 manual-only 时显示“人工复核”：未确认 → “待人工确认”并说明导出会被 409 拒绝；已全部确认 → “已确认可导出”，显示确认人/时间与 warning；
  - 新增“多材质提示（TIKTOK-COMPOSITION-003）”提示块，展示 warn 的 message 与 suggestion；
  - 导出闸门区显示当前目标市场与规则版本（例如 `泰国 TH · tiktok-1.4.0-2026-12-14`）；
  - 合规页数据来源说明同步更新为 t88 卖家资料字段与人工复核说明。
- 人工确认状态以服务端 `manual_reviews` 为准；当切换市场/规则后当前 `manual_review_rule_ids` 为空时，不再展示上一次检查遗留的确认记录（`copy-confirm-step.tsx` 同样按当前 `manual_review_rule_ids` 过滤 `manual_reviews`，避免卖家误以为当前市场已确认）。

### 4. 第 5 步：文案确认页引用信息

文件：`apps/web/src/components/product-steps/copy-confirm-step.tsx`、`apps/web/src/app/products/[id]/page.tsx`

- 新增“文案引用信息（目标市场 / 规则版本 / 卖家资料 / 人工复核）”卡片：
  - 目标市场（`marketRegionLabel`）、平台、规则版本（来自 `checkCompliance` 的 `rules_version`）；
  - 卖家资料 8 字段（空显示“未提供”），进口商品显示“是/否（本地生产）”；
  - 人工复核：显示待确认数量/rule_id，或“全部人工复核项已确认（N 条）”+ 每条 rule_id 的确认人/确认时间/确认字段/备注；
  - 多材质 warn（`TIKTOK-COMPOSITION-003`）时显示黄色提示 + suggestion。
- 父页 `products/[id]/page.tsx` 把 `onProductUpdated` 传给第 2 步，保证文案确认页读到最新的卖家资料。

### 5. 第 6 步：导出按钮与 warning

文件：`apps/web/src/components/product-steps/gallery-step.tsx`

- 第 6 步加载/刷新时调用 `checkCompliance` 获取当前闸门（不依赖导出响应头；后端 CORS 未 expose `X-Manual-Review-Confirmed`，浏览器读不到，因此通过校验接口拿权威状态）。
- 平台未通过或存在 blocking skipped 时：导出按钮禁用并显示“平台未通过，无法导出”，同时列出与第 4 步一致的 rule_id/缺失字段原因；网络失败不误判为通过。
- 仅 manual-only 且未全部确认：按钮禁用并提示待确认 rule_id，说明导出会被 409 拒绝；已全部确认：按钮可用并显示“已确认 N 条，可导出”、人工复核 warning（`manual_fields` / `manual_review_rule_ids`）；导出成功 notice 附带 warning。
- 导出接口返回 409 时仍显示 `ApiError` 的中文 `detail`，并回写闸门信息；非 TikTok 平台（Shopee/Lazada 等）不渲染平台闸门/人工复核 UI，按钮逻辑保持原样。

### 6. 合规页与导出页的原有 t84 行为保留

- 通用 8 条未通过（<100/存在 high 或 warn）仍然禁止导出；
- 非 TikTok 平台保持原 checkCompliance / export 流程，无平台附加 UI。
- t86 的“通用 100 但平台 409”“仅 manual 允许导出 + warning”逻辑继续有效，仅在 t89 下增加人工确认状态与确认人/时间展示。

## 二、修改文件清单（仅前端 + 文档/截图）

- `apps/web/src/lib/api.ts`
- `apps/web/src/components/new-product-upload.tsx`
- `apps/web/src/components/product-steps/seller-profile-card.tsx`（新增）
- `apps/web/src/components/product-steps/recognize-attributes-step.tsx`
- `apps/web/src/components/product-steps/manual-review-panel.tsx`（新增）
- `apps/web/src/components/product-steps/compliance-step.tsx`
- `apps/web/src/components/product-steps/copy-confirm-step.tsx`
- `apps/web/src/components/product-steps/gallery-step.tsx`
- `apps/web/src/app/products/[id]/page.tsx`
- `docs/平台规则/TikTok-Shop-卖家资料与人工确认前端.md`
- `docs/交付文档/screenshots/tiktok-data/*.png`

## 三、验证

### 命令

| 命令 | 结果 |
| --- | --- |
| `cd apps/web && rm -rf .next && pnpm build` | 通过（exit 0） |
| `cd apps/web && npx tsc --noEmit` | 通过（exit 0） |
| `cd apps/web && pnpm lint` | 通过（exit 0） |
| `git diff --check` | 通过（exit 0） |

### 真实 UI 验证

环境：API `http://127.0.0.1:8000` 已由后端用 t89 最新代码重启；Web 3000 为最新 standalone build；浏览器以管理员（运维E2E）登录。

1. **新建样衣页**：显示“目标市场”+“平台数据源（可选）”完整字段（联系人/电话/邮箱/响应时效/地址、原产国/进口商品、价格历史/市场参考价/活动记录 JSON、OCR 等）与来源说明；留空仍可提交。截图 `01-new-product-seller-fields.png`。
2. **第 2 步卖家资料卡**：在 T78 填写并保存 `Bugu Seller / +86 13800000000 / seller@example.com / Puning, Guangdong, China / 24 小时内 / China / 否（本地生产）`，保存成功；刷新后回读一致。截图 `02-step2-seller-profile.png`。
3. **第 4 步人工复核（T78 TH）**：初始平台 100 分但有 5 条 manual-only skipped（`TIKTOK-IMAGE-005..008`、`TIKTOK-IP-001`），`manual_review_confirmed=false`，导出闸门显示待确认 5 项且说明 409。截图 `04-compliance-manual-pending.png`、`03-gallery-manual-pending.png`（第 6 步按钮禁用提示）。
4. **逐条确认**：在合规页逐条勾选“我已人工核对上述字段”并点击“保存人工确认”，每条保存后页面重新执行 `checkCompliance`（约 35–50 秒，期间按钮显示“提交中…”），最终 5 条全部确认，展示确认人“运维E2E”与各条时间（22:38:57–22:43:30）。截图 `05-compliance-manual-confirmed.png`、`06-compliance-confirmed-top.png`。
5. **第 5 步文案引用信息**：显示目标市场 `泰国 TH`、规则版本 `tiktok-1.4.0-2026-12-14`、全部卖家资料字段、人工复核 5 条确认人/时间/字段。截图 `07-copy-confirm-refs-manual.png`。
6. **第 6 步导出**：确认后按钮恢复“下载素材包”，显示“人工复核已确认（5 条），可导出”与 warning；点击导出成功，notice 显示“素材包已开始下载。warning：人工复核项未自动验证：image.visual_analysis（需人工确认；…）”；下载成功。截图 `08-gallery-manual-confirmed.png`、`09-gallery-export-success-warning.png`。接口导出 200 且响应头 `X-Manual-Review-Confirmed` 为真（前端不读取响应头）。
7. **多材质提示**：临时将 T78 的目标市场切到 US 并把 `content.fabric` 改为 `100% cotton with polyester trim`（保留原描述，故通用 100），触发 `TIKTOK-COMPOSITION-003` warn（“检测到多种材质（cotton、polyester）并列…”）；第 5 步显示多材质提示块且当前市场无人工复核项时不再显示 TH 遗留确认记录。截图 `10-copy-confirm-multi-material.png`。
8. **非 TikTok 未回归**：`POST /generations/27246fa4-c6e1-4e52-aec7-fc4b9eacb0ea/compliance`（Lazada）返回 `platform=lazada, score=100, export_allowed=true, manual_review_required=false, rules_version=generic-0.3.1-llm`；Shopee/Lazada UI 不渲染 TikTok 平台闸门。

### 截图目录

`docs/交付文档/screenshots/tiktok-data/`

| 文件 | 说明 |
| --- | --- |
| `01-new-product-seller-fields.png` | 新建页卖家资料/价格历史/原产国/来源说明 |
| `02-step2-seller-profile.png` | 第 2 步卖家资料卡（已保存） |
| `03-gallery-manual-pending.png` | 第 6 步人工复核未确认：按钮禁用 + 409 原因 |
| `04-compliance-manual-pending.png` | 第 4 步人工复核待确认面板 |
| `05-compliance-manual-confirmed.png` | 逐条确认完成：确认人/时间/字段 |
| `06-compliance-confirmed-top.png` | 确认后顶部结论与导出闸门 |
| `07-copy-confirm-refs-manual.png` | 第 5 步引用信息：市场/规则版本/卖家资料/确认人时间 |
| `08-gallery-manual-confirmed.png` | 第 6 步确认后导出按钮可用与 warning |
| `09-gallery-export-success-warning.png` | 导出成功 notice 附带 warning |
| `10-copy-confirm-multi-material.png` | 第 5 步多材质提示（COMPOSITION-003 warn） |

## 四、测试数据与集成说明

- 使用现有 t78 测试样衣 `ccacffc2-e55c-451d-9a45-08fc1074e532` / active generation `cd4f1d43-1419-4e3b-adc8-c136af8e7929`。
- UI 验证过程中临时切换过该样衣/生成的目标市场为 US 并修改过 `content.fabric` 以制造多材质 warn；**已恢复为 TH、`92% Polyester / 8% Spandex`、原英文描述、原 `style.evidence`**，并用 `POST compliance` 确认当前返回 `score=100, platform_score=100, export_allowed=true, manual_review_confirmed=true, market_region=TH`，原人工确认 5 条保留。
- T78 第 2 步保存的卖家资料（Bugu Seller 等）属于本次 UI 测试写入；未删除该测试值（与页面展示一致）。
- 已知限制：
  1. `POST /generations/{id}/compliance` 为同步重算（LLM 检查），人工确认后页面需等待约 35–50 秒才能看到确认状态；这不是前端轮询缺失，而是接口本身耗时，期间已禁用重复提交并显示“提交中…”。后续若后端提供异步或缓存可优化。
  2. 导出响应头 `X-Manual-Review-Confirmed` 因当前 CORS 未 `expose_headers`，前端无法读取；前端以 `checkCompliance` 的 `manual_review_confirmed` 与 `export_allowed` 为准，并在下载成功 notice 中使用同一 warning 文本。
  3. 视觉分析、自动 OCR、店铺/联系方式、历史价等仍需人工复核/未实现；多材质提示仅针对 `TIKTOK-COMPOSITION-003`，不改变通用 8 条与既有导出闸门。
