# TikTok Shop 地区矩阵与数据源：前端接入（t77）

## 范围

只改前端（`apps/web/src/**`）与验收截图/本报告，不改后端业务行为，不改通用 8 条规则与导出闸门。

改动文件：

- `apps/web/src/lib/api.ts`：`MarketRegion`、`MARKET_REGION_OPTIONS`、`marketRegionLabel`、`defaultCurrencyForRegion`、`DATA_FIELD_LABELS` / `dataFieldLabel`；`Product` / `createProduct` 增加市场与数据源字段；`ComplianceCheck` 增加 `applicable` / `skipped` / `missing_fields`；`ComplianceResult` 增加 `rules_skipped_details` / `rules_not_applicable` / `market_region`。
- `apps/web/src/components/new-product-upload.tsx`：新建样衣“目标市场”选择（ID/TH/MY/VN/PH/US，默认 ID）与“平台数据源（可选）”输入卡。
- `apps/web/src/components/product-nav.tsx`：详情页头部显示“市场 XX”徽章。
- `apps/web/src/components/product-steps/recognize-attributes-step.tsx` / `studio-step.tsx` / `compliance-step.tsx` / `gallery-step.tsx`：把当前产品的 `market_region` 传给 `ProductNav`。
- `apps/web/src/app/products/page.tsx`：列表行显示市场徽章。
- `apps/web/src/components/product-steps/compliance-step.tsx`：合规页展示目标市场、地区快照提醒、skipped 原因与“本市场不适用”规则。

## 交互与语义

### 1. 新建样衣：目标市场

- 位置：第 1 步 `/start`，位于“品类”下方；六个选项：印尼（ID）、泰国（TH）、马来西亚（MY）、越南（VN）、菲律宾（PH）、美国（US），默认印尼（ID）。
- 创建时随 `POST /api/v1/products` 传 `market_region`；创建后不可修改（与品类一致）。切换市场会同步把价格币种改为该市场默认币种，用户仍可修改。
- 三品类选择（文胸 / 女裤 / 男裤）保留不变。

### 2. 平台数据源（可选，不阻塞流程）

- 右侧“平台数据源（可选）”卡片，顶部提示“未填=未提供”。
- 价格/币种：标价、促销价、运费、税费、币种；币种随市场自动填充（ID=IDR、TH=THB、MY=MYR、VN=VND、PH=PHP、US=USD），可手改。
- 认证/资质：一行一项手动录入，提交时拆成 `certifications: string[]`。
- 品牌授权：品牌名称、授权状态（未提供/已获品牌授权/未使用品牌无授权）、授权文件编号。
- OCR/图片文字：多行文本，明确标注“未提供（后端尚未接自动 OCR）”，提交 `ocr_text`。
- 所有数据源都可留空；空值不提交（undefined），即“未提供”，后端在合规时按 skipped 处理，不会伪造为通过。不要求填满才能继续流程。
- 图片视觉分析（`image.visual_analysis`）、视频信息等无法在前端手填的字段，合规页会在 skipped 列表中直接给出缺失字段名。

### 3. 详情/列表显示市场

- 详情页头部（`ProductNav`）：品类徽章旁增加“市场 印尼 ID”之类的徽章；第 4 步合规页元信息同时显示“目标市场 印尼 ID”。
- 样衣任务列表：每个样品编号行显示市场徽章（如“市场 印尼 ID”）。

### 4. 合规页：地区 skipped 不显示为通过

- 第 4 步合规检查完成后：
  - 结论卡显示“规则版本 · 目标市场 印尼 ID · 检查时间”；
  - TikTok 平台结论卡显示“已判 N 项 · 未判定 M 项”，并明确“未判定（不算通过）”；
  - 平台规则明细中，若后端返回 `applicable === false` 或 `skipped === true`，状态徽章显示“未判定（skipped）”或“本市场不适用”，不使用绿色的“通过”样式；
  - 新增“未判定规则（skipped · 不计为通过）”列表：逐条展示 `rule_id`、市场、reason（“缺数据”/“规则未实现”）、**缺少字段**（用 `dataFieldLabel` 将 `product.attributes.material` 等映射为中文标签，如“材质”、“原产地”、“进口信息”、“图片宽度”、“图片高度”、“图片视觉分析”）、后端返回的 `detail`；
  - 新增“本市场不适用规则（不计分，也不算通过）”：展示 `rules_not_applicable` 的 rule_id 列表。
- 通用 8 条规则与导出闸门保持原逻辑：通用合规分单独计算，TikTok 平台分数仅作附加报告，不影响导出闸门。
- 重建/切换刷新：合规自动检查的 effect 依赖当前 generation；当 generation 切换时先清空旧结果再按新 generation 快照重新检查。若产品目标市场在生成文案之后被改动，而当前 generation 快照仍是旧市场，页面会显示黄色提示“当前展示的是旧市场快照，请重新生成文案后复查”。

## 验证

环境：API 8000 使用 t76 最新代码重启；Web 3000 使用最新生产构建（`.next/standalone`）重启。

### 自动检查

在 `apps/web` 下：

- `npx tsc --noEmit` → 通过（TSC_OK）
- `pnpm lint` → 通过（LINT_OK）
- `pnpm build` → 通过（BUILD_OK）
- `git diff --check` → 通过（DIFF_CHECK_OK）

说明：一次 `pnpm build` 因旧 standalone 服务仍占用 `.next/standalone` 文件报 `ENOTEMPTY`；停掉 3000 端口服务后清 `.next` 重新构建通过，属环境占用不是代码问题。

### 实际联调

测试样品 `e3975a15-d8d4-45ea-8839-f366e7bb49f7`（标题“地区合规测试-印尼”，文胸）：创建时 `market_region=ID`，填写价格 129000 / IDR、品牌 UTO、已授权、授权文件号、认证（GOTS 认证、检测报告），未填 OCR/运费/税费等。

- 印尼（ID）合规结果：`market_region=ID`、通用合规 85 分（不可导出）、TikTok 平台 85 分，已判 11 项、未判定 16 项；`rules_not_applicable` 含 TIKTOK-COMPOSITION-003、ORIGIN-001、TITLE-FORMAT-001；skipped 明细含 `missing_fields`（材质、原产地、进口信息、图片宽度/高度、视频列表/数量/大小、图片视觉分析等）且 `reason=missing_data`，detail 明确“已转人工复核（不是通过）”。
- 重建验证：将测试样品市场改为 US 后重新生成文案（新 generation `2925177c-94ad-4289-ba60-f3418215e9a0`，promo/en）并设为当前版本；合规页自动按新快照刷新为“目标市场 美国 US”，已判 2 项、未判定 1 项（TIKTOK-COMPOSITION-003，原因“规则未实现”），不适用规则列表随地区变化（US 下多数 TikTok 规则不适用）。验证了 generation 切换后页面会清空旧结果并重新检查、市场与 skipped 数据随快照更新。
- 数据源输入路径：新建表单展示目标市场 6 选项与平台数据源卡片；创建请求已携带 `market_region` 与价格/币种/品牌/认证等字段（创建后的 Product 返回 `market_region=ID`、`currency=IDR`、`price=129000`、`brand=UTO`、`brand_authorized=true`）。
- 三品类：`/start` 品类按钮仍为文胸/女裤/男裤；合规页在非 TikTok 平台保持通用规则与“平台规则待接入”提示。

### 截图

目录：`docs/交付文档/screenshots/tiktok-region/`

1. `01-new-product-region-data.png`：新建样衣页目标市场下拉 + 平台数据源输入卡。
2. `02-detail-market-header.png`：详情页头部市场徽章与“目标市场 印尼 ID”元信息（检查中状态）。
3. `03-compliance-region-top.png`：ID 合规结果：通用 85 不可导出、TikTok 平台 85（已判 11 · 未判定 16）、目标市场/规则版本/检查时间。
4. `04-compliance-skipped-reasons.png`：skipped 列表，含中文缺失字段与原因说明。
5. `05-list-market-badge.png`：样衣任务列表市场徽章。
6. `06-us-region-rebuilt-top.png`：重建后 US 合规结果（目标市场 美国 US，已判 2 · 未判定 1）。
7. `07-us-skipped-reasons.png`：US 未判定列表（规则未实现）与本市场不适用规则列表。

## 已知限制

- 后端尚未接自动 OCR/图片视觉分析，前端只提供 OCR 文本手动输入；`image.visual_analysis`、视频字段由 Compliance 返回的 skipped 明细展示，不在新建表单填。
- 目标市场创建后不可修改；若后续在数据层调整产品市场，需要重新生成文案获得新快照，页面已提示旧快照。
- 测试数据：`e3975a15-...` 当前市场为 US；不影响通用流程，仅作联调痕迹。

---

## t82 追加：skipped 三分类与数据源来源说明

配合 t81（ORIGIN-003 误报修复与剩余 skipped 数据源收口）的前端接入；只改前端展示与提示，不改通用 8 条规则、三品类选择与导出闸门。

### 1. skipped 三分类

合规页的“未判定规则（skipped · 不计为通过）”区域现在明确分成三类，全部使用黄色系提示，三类都不会显示成“通过”，也不参与通用 8 条导出闸门：

| 分类 | 判定依据（后端 `rules_skipped_details`） | 页面提示 |
|---|---|---|
| 人工复核 | `reason === "missing_data"` 且 `manual_fields` 非空，或 `field_reasons` 任一值含“人工” | 字段无法自动获取，当前为人工未提供；请补录或人工复核，不是通过 |
| 缺数据（可补） | `reason === "missing_data"` 且缺失字段都能通过补齐商品数据/价格/图片等信息解决 | 补齐商品数据并重新生成文案后平台规则才会重新评估，当前不是通过 |
| 未实现 | `reason === "rule_not_implemented"` | 后端尚未实现该类型规则的自动判定，已转人工复核，不是通过 |

- 顶部汇总徽章显示三类数量（如“人工复核 9 项 / 缺数据（可补） 5 项 / 未实现 0 项”），并重申“三类都是未判定，不是通过；平台规则仅作附加提示，不影响通用 8 条导出闸门”。
- 每个分类块显示提示语和条目列表；条目保留规则 ID、市场、分类徽章、`missing_fields`（优先用 `missing_field_labels` 中的中文名，缺省时用 `dataFieldLabel` 兜底）；人工复核字段额外带“人工未提供”小标签；`detail` 原样展示。
- `api.ts` 的 `ComplianceResult.rules_skipped_details` 类型补充 t81 字段：`missing_field_labels`、`manual_fields`、`field_reasons`。

### 2. 新增数据源与自动来源说明

t81 没有为历史价、市场参考价、活动记录、店铺名称/联系方式新增数据库列（`platform_rules.py` 中注明尚未落库），后端只在 skipped 明细里按“人工未提供”返回。因此前端不新增不会生效的假输入，而是：

- 在合规页 TikTok 平台明细下方新增“数据来源说明（自动 / 人工）”卡片：
  - 自动读取：图片宽高（上传/生成图片时由服务端写入）；商品品类与属性（第 2 步识别或人工确认后写入）；新建样衣时填写的价格、币种、品牌授权、认证与 OCR 文字。
  - 人工复核：图片/视频视觉分析、自动 OCR、历史价、市场参考价、活动记录、店铺名称/联系方式等暂无法自动获取或尚未落库，未提供时归入“人工复核”，不计为通过。
- 在新建样衣页“平台数据源（可选）”卡片底部增加数据来源说明：图片宽高自动、商品属性来自第 2 步、本卡内容随创建提交；历史价/市场参考价/活动记录/店铺名称/联系方式暂未落库，合规页会归入“人工复核（不是通过）”。
- 已保留的输入入口：价格/币种（含标价、促销价、运费、税费）、认证/资质、品牌授权、OCR 文字；均为可选，不填=未提供。

### 3. ORIGIN-003 展示

t81 后端已修复：普通服装品类缺认证不再进入 ORIGIN-003 的 high/skipped，而是 pass（“非受管制品类，不要求提交该类认证”）；只有受管制品类（食品/保健品/化妆品）缺对应认证才提示 high。前端没有对 ORIGIN-003 做任何硬编码特殊处理，直接展示后端返回的 level/skipped 结果。实测文胸（非受管制）ID 检查中 `TIKTOK-ORIGIN-003` 为 `pass`、`skipped=false`，不在 skipped 列表；受管制提示仍由后端按品类判定。

### 4. t82 验证

- 重启 API 8000 加载 t81 最新代码，重新构建并重启 Web 3000；`npx tsc --noEmit`、`pnpm lint`、`pnpm build`、`git diff --check` 均通过。
- 文胸测试样品 `e3975a15-d8d4-45ea-8839-f366e7bb49f7`，ID 版本 generation `46682669-8e7e-46b1-b15e-3f6256f7a7c9`：`rules_version=tiktok-1.2.0-2026-12-14`，通用合规 85 分（不可导出）、TikTok 平台 85 分；skipped 共 14 项 → 人工复核 9 项、缺数据（可补）5 项、未实现 0 项。人工复核示例：TIKTOK-IMAGE-005/006/007/008（`image.visual_analysis`）、TIKTOK-CLAIM-EFFICACY-001/003、TIKTOK-ABSOLUTE-001（`image.ocr_text`）、TIKTOK-IP-001、TIKTOK-IP-003（OCR/视觉/店铺名/联系方式）；缺数据（可补）示例：TIKTOK-COMPOSITION-002（商品材质）、TIKTOK-ORIGIN-002（原产国、进口商品字段）、TIKTOK-IMAGE-001/003（图片宽高）、TIKTOK-PROMO-002（促销价、运费、税费）。
- US 版本 generation `2925177c-94ad-4289-ba60-f3418215e9a0`：skipped 1 项 → 未实现 1 项（TIKTOK-COMPOSITION-003），人工复核 0 项、缺数据（可补）0 项。
- 页面截图验证了三类徽章汇总、人工复核分组（含“人工未提供”字段标签）、缺数据（可补）分组、未实现分组、数据来源说明卡片与新建页数据来源备注。
- ORIGIN-003 后端结果验证：ID 下 `TIKTOK-ORIGIN-003` = pass（非受管制品类），未出现在 skipped/high 中。

### 5. t82 追加截图

目录：`docs/交付文档/screenshots/tiktok-region/`

8. `08-skipped-three-categories-id.png`：ID 合规页 skipped 三类汇总（人工复核 9 / 缺数据（可补）5 / 未实现 0）与人工复核分组。
9. `09-skipped-missing-group.png`：缺数据（可补）分组（材质、原产地、图片宽高、促销价等字段）。
10. `10-data-source-legend.png`：数据来源说明（自动/人工）卡片。
11. `11-skipped-unimplemented-us.png`：US 合规页未实现分组（TIKTOK-COMPOSITION-003）。
12. `12-new-product-source-note.png`：新建样衣页平台数据源卡片的数据来源备注。

### 6. t82 变更文件

- `apps/web/src/lib/api.ts`
- `apps/web/src/components/product-steps/compliance-step.tsx`
- `apps/web/src/components/new-product-upload.tsx`
- 本报告追加与上述 5 张截图

### 7. 遗留 / 边界

- 历史价、市场参考价、活动记录、店铺名称/联系方式没有后端落库字段，前端无可提交入口；补齐后端字段后再补输入。
- 自动 OCR 与图片/视频视觉分析仍未接入，分别由 OCR 文字手动输入和 skipped“人工复核”展示。
- 测试样品当前 `market_region=US`，active generation 为 US promo 版本；不影响其他数据。
