# TikTok Shop 平台规则前端展示（t71）

## 范围与语义

- 只改前端展示：`apps/web/src/components/product-steps/compliance-step.tsx`、`apps/web/src/lib/api.ts`。
- 不改后端规则判断、不改通用 8 条规则、不新增平台选择器。
- **平台层是附加报告，不改变通用 `score/export_allowed`**：当前 TikTok 页通用合规 100 分、可导出；TikTok 平台规则 70 分、18 项已判、12 项 skipped，页面明确写“未参与导出闸门（当前仅提示）”。
- 平台分 < 100 或 skipped > 0 时用黄色“平台规则待完善/未全量覆盖”，不显示绿色“TikTok 合规通过”。

## 页面改动

### 1. 顶部“合规结论”双结论卡

`compliance-step.tsx` 在错误提示之后、主体网格之前新增独立结论区：

- 左卡：**通用合规** —— `100 分`、绿色“可导出”，说明“导出闸门只看通用 8 条规则；下方平台规则是附加报告，不改变此分数”。
- 右卡：**TikTok Shop 平台规则（附加）** —— `70 分`、`已判 18 项 · 未覆盖 12 项`、黄色“待完善”、文案“平台规则待完善 / 未全量覆盖；未参与导出闸门（当前仅提示）”。
- 顶部显示完整 `rules_version: tiktok-1.0.0-2026-12-14` 与检查时间；平台标签用 `TikTok Shop`，不再直接显示机器值 `tiktok`。

### 2. 规则引擎与规则来源

- “规则引擎”卡把原来写死的“2 个平台”改为“通用规则 8 / 平台规则 18”；规则版本展示完整字符串（空间不足时截断，`title` 保留全文）。
- 新增“规则来源”卡：读取 `ComplianceResult.rule_sources`，逐条显示可点击 `source_title`（`target=_blank`、`rel=noopener noreferrer`）、`effective_date`、覆盖规则数；当前 TikTok 返回 8 个来源页面。
- 非 TikTok（Shopee/Lazada）显示“通用规则（平台官方规则待接入）”，不渲染平台明细和来源列表，页面布局不新增空块。

### 3. 每条 check 的来源标识

- 通用 8 条规则：在等级徽章旁增加灰色“通用规则”标签，明确不是平台规则。
- TikTok 平台明细：新增“TikTok 平台规则明细（附加）”区块，逐条展示 18 项：
  - `category`、`rule_id`、等级（通过/需修改/高风险）；
  - 平台标签 `TikTok Shop`；
  - 紧凑来源标签：`来源：{source_title} ↗`，点击打开 `source_url`，完整标题在 `title` 中；
  - `effective_date`（如 2026-12-10）；
  - `message` / `suggestion`。
- `ComplianceCheck` 增补可选 `platform/source_url/source_title/effective_date/confidence`；`ComplianceResult` 增补 `platform/engine_version/platform_fallback/rule_sources/rules_applied/rules_skipped/platform_checks/platform_score/platform_export_allowed`。

### 4. 文案纠偏

- 合规分主标题：TikTok 页从“合规通过”改为“**通用合规通过**”，副文案说明平台规则见上方附加报告。
- 左侧闸门卡：TikTok 页从“合规闸门”改为“**通用合规闸门**”，底部说明“导出闸门只看通用合规分；平台规则当前为附加提示，不参与此闸门”。
- 删除“示例规则；实际上线以平台最新规则为准”的模糊表述，改为“导出以通用合规分为准；平台规则仅作提示”。
- 未出现“官方规则未确认”字样。

## 验证

- `npx tsc --noEmit`：通过。
- `pnpm lint`：通过。
- `pnpm build`：通过（Next.js standalone 构建成功）。
- 浏览器验证（admin `ops_e2e`，API 用 t70 最新代码重启后）：
  - 产品 `IMG_4733`（`9335df88-6b37-4743-811e-bfa56bd1bf06`），generation `90775ef6-6734-4252-8bfa-328cb8c20fc5`：通用 100/可导出；平台 70/18 已判/12 skipped；规则版本 `tiktok-1.0.0-2026-12-14`；来源 8 个；平台明细每项带来源标签和生效日。
  - Shopee 产品 `无痕果冻条聚拢文胸`（generation `a7e584af-cc27-46b6-b541-6904a27a7905`）：显示“通用规则（平台官方规则待接入）”，无 TikTok 明细。
- 截图：
  - `docs/交付文档/screenshots/tiktok-rules/01-compliance-top.png`（100/70 双结论）
  - `docs/交付文档/screenshots/tiktok-rules/02-rule-sources.png`（规则引擎、8 条来源、规则版本）
  - `docs/交付文档/screenshots/tiktok-rules/03-platform-checks.png`（平台明细、来源标签、生效日）
  - `docs/交付文档/screenshots/tiktok-rules/04-shopee-fallback.png`（非 TikTok fallback）

## 数据事实备注

- 实际接口 `POST /generations/{id}/compliance` 返回：`score=100`、`export_allowed=true`、`platform=tiktok`、`platform_score=70`、`platform_export_allowed=false`、`platform_fallback=false`、`rules_applied` 18 项、`rules_skipped` 12 项、`platform_checks` 18 项、`rule_sources` 8 项。
- 本次未修改后端；联调前旧 API 进程未加载 t70 新字段，重启 `uvicorn app.main:app --host 127.0.0.1 --port 8000` 后页面才拿到平台字段。
- 未 commit。
