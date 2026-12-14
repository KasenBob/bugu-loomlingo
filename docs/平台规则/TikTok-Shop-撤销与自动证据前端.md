# TikTok Shop 撤销/驳回与自动 OCR/视觉证据前端（t95）

依赖：t93 人工确认撤销/驳回审计、t94 自动 OCR/视觉分析（Qwen）。本次只改前端，不改后端、通用 8 条导出闸门、三品类流程与长图/ZIP 导出。未 commit。

## 1. 改动文件

| 文件 | 改动 |
| --- | --- |
| `apps/web/src/lib/api.ts` | 补 t93/t94 类型与接口：`ManualReview.status/revoked_by/revoked_at/review_note`；`revokeManualReview` / `rejectManualReview`；`AutoEvidenceImage` / `AutoEvidenceResult` / `runAutoEvidence`；`Product.visual_analysis` 结构化字段。 |
| `apps/web/src/components/product-steps/manual-review-panel.tsx` | 已确认行新增“撤销确认 / 驳回”按钮与原因输入；显示确认人/时间/备注与最近撤销/驳回操作人/时间/原因；操作后重新 `checkCompliance` 刷新闸门，错误中文提示。 |
| `apps/web/src/components/product-steps/auto-evidence-card.tsx`（新增） | 第 2 步“自动 OCR / 视觉证据（AI）”卡片：状态、分析时间、模型、置信度、来源图缩略图、自动 OCR 文本、视觉特征；“AI 提取 / 重新 AI 提取”按钮；手工 OCR 输入与保存；低置信（<65%）标“需人工复核”；重新识别/图片变更后旧证据失效且不展示过期结果。 |
| `apps/web/src/components/product-steps/recognize-attributes-step.tsx` | 第 2 步卖家资料卡后接入自动证据卡；`onRecognize` 成功后置 `evidenceInvalidated=true`，让旧证据立即隐藏并提示重新提取。 |
| `apps/web/src/components/product-steps/compliance-step.tsx` | 平台规则明细中 OCR/IMAGE/IP 相关规则显示证据来源徽章（AI 提取含置信度 / 人工填写 / 缺失 / AI 低置信需人工复核）；数据来源说明更新为 t94（Qwen 自动 OCR/视觉、低置信不算通过、手工 OCR 优先）。 |
| `apps/web/src/components/product-steps/gallery-step.tsx` | 区分“当前已确认”（`status=confirmed`）与“撤销/驳回记录”；待确认区块展示撤销/驳回操作人、时间、原因；人工确认列表不再把 revoked/rejected 当已确认。 |
| `apps/web/src/components/product-steps/copy-confirm-step.tsx` | 文案确认页人工复核列表显示状态徽章（已确认 / 已撤销·待重新确认 / 已驳回·待重新确认）、确认人/时间/备注、最近撤销/驳回人/时间/原因；只统计 `confirmed` 条数。 |

## 2. 关键行为说明

### 2.1 人工确认撤销/驳回（t93）

- 仅 `admin / labeler / reviewer` 可操作；普通用户只读。
- 每条已确认规则显示：确认人、确认时间、确认备注、确认字段；若历史上有撤销/驳回记录，额外显示“最近撤销/驳回记录：操作人 · 时间 · 原因”。
- 点击“撤销确认 / 驳回”后：
  1. 调用 `POST /api/v1/generations/{id}/manual-reviews/{rule_id}/revoke|reject`（可带原因）；
  2. 立即重新调用 `checkCompliance(generationId)`，用后端重新评估的 `export_allowed`、`manual_review_pending_rule_ids`、`manual_reviews` 刷新父组件；
  3. 前端绝不自行把行改成“已确认/待确认”，避免与后端 409 不一致；
  4. 撤销/驳回失败时展示中文错误（如“撤销确认失败：…”），保留当前结果。
- 第 6 步导出按钮、待确认提示、第 5 步人工复核记录都基于同一份 `ComplianceResult`；撤销/驳回后回到第 4 步页面刷新即恢复“待人工确认”，导出仍会被后端 409 拒绝，重新勾选确认后 `status=confirmed` 并保留撤销审计。

### 2.2 自动 OCR / 视觉证据（t94）

- 卡片位于第 2 步卖家资料卡之后，展示：
  - 状态徽章：`尚未 AI 提取` / `AI 提取中…` / `AI 已提取` / `AI 低置信 · 需人工复核` / `已失效 · 需重新提取`；
  - 分析时间、模型、置信度（≥65% 才视为可用）、生效 OCR 来源；
  - 来源图缩略图与角色（主图/细节图）、自动 OCR 文本、视觉分析特征、摘要；
  - 手工 OCR 文本域 + “保存手工 OCR”：保存后优先于自动 OCR；自动 OCR 只展示在只读区，不预填进手工输入框。
- “AI 提取”调用 `POST /api/v1/products/{id}/auto-evidence`；失败展示中文错误并可继续手工 OCR/人工复核。若已有手工 OCR，响应 `manual_overridden=true` 时保留手工文本不被覆盖。
- 低置信/不可用（`confidence < 0.65` 或 `usable=false`）：卡片标“需人工复核”，合规页证据来源显示“AI 低置信 X% · 需人工复核”，不会记为通过。
- 重新识别（`重新识别属性`）后本地 `evidenceInvalidated=true`：隐藏旧视觉/OCR/特征，徽章变“已失效 · 需重新提取”，旧的“AI 已提取”成功提示也隐藏；点击“重新 AI 提取”成功后才恢复显示。
- 图片变化（新增/删除上传图、替换主图）时，卡片根据 `visual_analysis.evidence` 中的来源图 URL 与当前“主图 + 前 2 张上传图”比较；不一致时同样视为过期并隐藏旧结果。
- 权限：`admin / labeler / user`（商品所有者）可点击 AI 提取与保存手工 OCR；`reviewer` 只读。

### 2.3 合规页证据来源（t95）

- 规则结果本身不带逐条 `evidence_source` 字段，前端根据商品上的 `ocr_text` / `visual_analysis` 推导：
  - **视觉证据**：`TIKTOK-IMAGE-005/006/007/008`、`TIKTOK-IP-001`；
  - **OCR 证据**：`TIKTOK-CLAIM-EFFICACY-001/003`、`TIKTOK-ABSOLUTE-001/002`、`TIKTOK-IP-001`、`TIKTOK-IP-003`。
- 徽章取值：
  - `视觉证据：AI 提取 100%` / `AI 低置信 50% · 需人工复核` / `缺失`；
  - `OCR 证据：AI 提取 100%` / `人工填写` / `缺失` / `AI 低置信 X% · 需人工复核`。
- 缺失、低置信与人工填写都只是“证据来源”，后端 `level` 与导出闸门不受前端影响；人工 OCR 为空时不会伪造通过。
- 集合需与后端 `tiktok.rules.json` 的 `requires_data` 同步维护（有新增依赖 `image.ocr_text` / `image.visual_analysis` 的规则时补集合）。

## 3. 验证

### 3.1 静态检查

| 命令 | 结果 |
| --- | --- |
| `cd apps/web && pnpm build` | 通过（退出码 0） |
| `cd apps/web && pnpm exec tsc --noEmit` | 通过（退出码 0） |
| `cd apps/web && pnpm lint` | 通过（退出码 0） |
| `git diff --check` | 通过（退出码 0） |

### 3.2 真实接口 / 页面联调

环境：API 8000 用 t93/t94 最新代码重启（`/revoke`、`/auto-evidence` 未登录 401）；web 3000 用当前构建启动。测试商品 `T78地区数据源-泰国`（`ccacffc2-e55c-451d-9a45-08fc1074e532`，generation `cd4f1d43-1419-4e3b-adc8-c136af8e7929`，TH）。

1. 自动证据（第 2 步）：
   - 初始无 AI 证据显示“尚未 AI 提取”和“AI 提取”按钮，手工 OCR 输入框可编辑（截图 01）。
   - 点击“AI 提取”返回 200：`confidence=100%`、模型 `qwen3.7-plus`、自动 OCR 文本 `UTO`、视觉特征/摘要/来源图正常；原有手工 OCR `Composition: 92% Polyester 8% Spandex` 未被覆盖（截图 02）。
   - 重新识别属性后卡片立即变为“已失效 · 需重新提取”，隐藏旧结果且手工 OCR 输入框不显示过期自动值（截图 09）。
   - 临时将 `visual_analysis.confidence` 置 0.5 验证低置信展示：徽章“AI 低置信 · 需人工复核”，并提示不会按通过处理；验证后已恢复 1.0（截图 10）。
2. 合规页：
   - 重新检查后平台规则明细中 IMAGE-005/006/007/008 显示“视觉证据：AI 提取 100%”，OCR 规则显示“OCR 证据：人工填写/AI 提取/缺失”（截图 03）。
   - 自动视觉识别出 IMAGE-005 high（多张图未展示不同角度），平台分 85、导出关闭，说明低置信/自动证据不会伪造通过；未改变通用 8 条闸门。
3. 撤销/驳回与审计：
   - 清空自动证据后 T78 为 manual-only 场景（平台 100，manual 8 项，已确认 5 项、待确认 3 项）。
   - 第 4 步：对 IMAGE-005 填原因并“撤销确认”→ 状态“已撤销 · 待重新确认”，待确认 3→4，显示最近撤销/驳回记录（截图 05）。
   - 对 IMAGE-006 填原因并“驳回”→ 状态“已驳回 · 待重新确认”，待确认 4→5（截图 06）；随后重新确认 IMAGE-005，状态恢复 `confirmed` 且撤销审计保留（DB 查询确认 `status=confirmed` 且 `revoked_by/review_note` 保留）。
   - 第 6 步：导出按钮禁用为“待人工确认，无法导出”，显示待确认规则、撤销/驳回记录（IMAGE-005 已重新确认、IMAGE-006 已驳回）；第 5 步显示状态徽章、确认人/时间/备注与撤销/驳回人/时间/原因（截图 07、08）。
   - 第 4 步人工确认区显示已确认项操作按钮、审计与待确认计数（截图 04）。

### 3.3 截图

目录：`docs/交付文档/screenshots/tiktok-undo-auto/`

| 文件 | 内容 |
| --- | --- |
| `01-auto-evidence-empty.png` | 第 2 步自动证据未提取 + AI 提取按钮 + 手工 OCR |
| `02-auto-evidence-extracted.png` | AI 提取成功：置信度/模型/来源图/自动 OCR/视觉特征/手工 OCR 保留 |
| `03-compliance-evidence-badges.png` | 合规页平台规则证据来源徽章（视觉 AI 提取 100%） |
| `04-manual-review-confirmed-actions.png` | 人工确认区已确认项 + 撤销确认/驳回按钮 |
| `05-manual-revoked-audit.png` | 撤销后待确认恢复 + 撤销人/时间/原因 |
| `06-manual-rejected-audit.png` | 驳回后待确认恢复 + 驳回人/时间/原因 |
| `07-gallery-pending-audit.png` | 第 6 步待人工确认 + 撤销/驳回记录 |
| `08-copy-confirm-manual-audit.png` | 第 5 步人工复核状态与审计（含待确认提示） |
| `09-evidence-stale-after-rerecognize.png` | 重新识别后自动证据失效、隐藏过期结果 |
| `10-auto-evidence-low-confidence.png` | 低置信 50% 标“需人工复核” |

## 4. 说明与限制

- 测试过程中 T78 商品/生成记录的 `visual_analysis`、`ocr_text`、人工复核记录、通用文案等数据被用于联调（包括撤销/驳回/重新确认与临时改置信度后恢复），仅影响本地测试库；未改任何业务代码。
- 自动证据来源图的“来源”字段目前后端返回 `image` 等标识，界面按 `source==='upload'` 显示“手工上传”，否则显示后端原值。
- 视频视觉分析当前后端未自动提取，相关规则仍按人工复核/未判定处理；OCR/视觉失效提示只在第 2 步卡片内完成，合规页证据来源基于库内最新商品字段推导。
- 未修改通用 8 条规则、导出闸门逻辑、三品类识别/生成流程与长图/ZIP 导出；未 commit。
