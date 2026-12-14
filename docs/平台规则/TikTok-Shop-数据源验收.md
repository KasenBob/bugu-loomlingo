# TikTok Shop 数据源收口验收（t83）

日期：2026-12-14  
范围：t81 后端（ORIGIN-003 收窄、skipped 数据源收口）与 t82 前端（skipped 分类、数据源说明）。只验收，不改业务代码。  
结论：**通过（有限制）**。按本轮验收口径，**满足开 A 的前置条件**；限制是视觉分析、自动 OCR、店铺/联系方式等仍无法自动获取，保留人工复核，不伪造通过。

## 1. 验收结论摘要

| 验收项 | 结果 | 结论 |
|---|---|---|
| 1. ORIGIN-003 普通品类不 high；受管制品类仍提示 | 通过 | 普通男裤 pass；受管制品类无认证 high、提供 BPOM 后 pass |
| 2. skipped 数据源契约与人工未提供 | 通过 | T78 6 项全部归“人工复核”；4743 10 人工 / 4 缺数据 / 1 未实现；无视频、无促销 pass |
| 3. 六地区矩阵与三品类回归 | 通过 | 六地区 v1.2.0 矩阵一致；通用 8 条、平台 advisory、导出不回归 |
| 4. 自动化检查 | 通过 | 198 passed；ruff/lint/tsc/build/diff 通过 |
| 5. 报告与截图 | 通过 | 本报告；`tiktok-rules/t83-01`、`t83-02` |

## 2. 环境与版本

- 工作区：当前未提交的 t81/t82 改动；后端已重启加载当前代码；前端重新构建并重启 3000。
- 规则版本：`tiktok-1.2.0-2026-12-14`（API、合规页、规则来源均显示）。
- 验收产品：
  - `T78地区数据源-泰国`（文胸测试样衣，TH，含品牌/价格/认证/OCR/新上传图宽高）；用于验证人工复核与数据源。
  - `IMG_4743`（男裤，GLOBAL/ID 克隆）；用于 ORIGIN-003 普通品类、缺数据分组与回归。
  - `IMG_4733`（女裤）、`P0 文胸 E2E`（文胸）、`IMG_4744`（男裤 85 分预期阻断）；用于三品类与导出回归。

## 3. ORIGIN-003：普通品类不误报，受管制品类仍提示

直接调用 `evaluate_platform_rules`（服务层，当前规则文件）：

| 场景 | 品类来源 | 结果 |
|---|---|---|
| 普通男裤（4743），未提供认证 | `men_panty` | `TIKTOK-ORIGIN-003` **pass**，文案“非受管制品类，不要求提交该类认证…” |
| 受管制品类（临时把 attributes.category 设为 `beauty_and_personal_care_cosmetics`），未提供认证 | 受管制品类 | `TIKTOK-ORIGIN-003` **high**，提示缺少 BPOM 等认证 |
| 同上，提供 `certifications=["BPOM"]` | 受管制品类 | `TIKTOK-ORIGIN-003` **pass** |

- 普通文胸/女裤/男裤不命中受管制品类；没有硬编码品类，按 `garment_type` / `attributes.category` 解析。
- 该验证为临时修改同一商品属性后立即恢复，未留下业务数据变更。

## 4. skipped 数据源与人工未提供

### 4.1 T78（TH，数据源齐全）——6 项全部人工复核

`evaluate_platform_rules` 返回（当前版本）：applied 13 / skipped 6 / not_applicable 11，平台分 94，规则版本 `tiktok-1.2.0-2026-12-14`。

全部 6 项 skipped：

| rule_id | reason | missing_fields / manual_fields | field_reasons |
|---|---|---|---|
| TIKTOK-IMAGE-005 | missing_data | image.visual_analysis | 人工未提供 |
| TIKTOK-IMAGE-006 | missing_data | image.visual_analysis | 人工未提供 |
| TIKTOK-IMAGE-007 | missing_data | image.visual_analysis | 人工未提供 |
| TIKTOK-IMAGE-008 | missing_data | image.visual_analysis | 人工未提供 |
| TIKTOK-IP-001 | missing_data | image.visual_analysis | 人工未提供 |
| TIKTOK-IP-003 | missing_data | store.name、store.contact_links | 人工未提供 |

- `manual_fields` 与 `field_reasons` 已填充；`detail` 明确“已转人工复核（不是通过）”。
- 视频字段完全未采集时 `TIKTOK-IMAGE-004` 不误报：T78 中为 pass（“条件不适用”）；显式 `videos=[]` 也 pass；2MB pass、6MB warn 由测试覆盖。
- T78 已填写价格/认证字段：`TIKTOK-PROMO-002`、`TIKTOK-PROMO-003` 均为 pass；无促销时不要求历史价/市场参考价/活动记录。
- 新上传图 1290×952 已落库：`TIKTOK-IMAGE-001` pass、`TIKTOK-IMAGE-003` 非方形 warn；没有因为旧图缺宽高误判。

### 4.2 IMG_4743（GLOBAL/ID，旧数据 + 缺价格字段）——10 人工 / 4 缺数据 / 1 未实现

| 分组 | 数量 | 规则 |
|---|---:|---|
| 人工复核（manual_fields 含“人工未提供”） | 10 | IMAGE-005/006/007/008、CLAIM-EFFICACY-001/003、ABSOLUTE-001（OCR）、IP-001、IP-002、IP-003 |
| 缺数据（可补） | 4 | COMPOSITION-002（material）、ORIGIN-002（origin/imported）、IMAGE-001（旧图无宽高）、PROMO-002（价格基础字段） |
| 未实现 | 1 | COMPOSITION-003（跨字段一致性，规则未实现） |

- 分类与条数在合规页实际显示：`人工复核 10 项 / 缺数据（可补） 4 项 / 未实现 1 项`（见 `t83-02-skipped-groups-4743.png`）。
- 旧图无宽高是真实历史数据问题，归“缺数据（可补）”，不是伪造 pass；重新上传/生成后写入宽高即可自动判定。
- 无视频、无促销时，视频与促销规则不会强制要求缺失数据；价格基础字段缺失时 `PROMO-002` 才 skipped。

### 4.3 剩余 skipped 清单与原因（当前可自动范围）

- **视觉分析**：`image.visual_analysis` / `video.visual_analysis` 尚未接入模型，IMAGE-005–008、IP-001 归人工复核。
- **OCR**：`image.ocr_text` 仅支持新建表单手工录入，未提供时 CLAIM-EFFICACY-001/003、ABSOLUTE-001、IP-001/003 人工复核。
- **店铺信息**：`store.name` / `store.contact_links` 未落库，IP-003 人工复核。
- **品牌授权/认证**：表单提供后可判；未提供时 IP-002 / ORIGIN-003 相关规则按各自语义提示，不伪造通过。
- **价格历史/市场参考价/活动记录**：仅命中促销/比价/历史价宣称时需要；没有这些宣称时相关规则 pass；需要时缺数据走 skipped/人工复核（t81 测试覆盖）。
- **未实现规则**：`TIKTOK-COMPOSITION-003`（跨字段一致性）固定以 `rule_not_implemented` 展示。

## 5. 六地区矩阵回归（tiktok-1.2.0-2026-12-14）

同一 4743 文案、未填写额外价格/品牌字段的克隆生成（临时数据已删除）：

| 市场 | applied | skipped | not_applicable | 平台分 |
|---|---:|---:|---:|---:|
| ID | 13 | 14 | 3 | 94 |
| TH | 8 | 11 | 11 | 94 |
| MY | 9 | 11 | 10 | 94 |
| VN | 8 | 11 | 11 | 94 |
| PH | 8 | 11 | 11 | 94 |
| US | 2 | 1 | 27 | 85 |

- ID 的 `TIKTOK-ORIGIN-003` 已是 pass；US 的 `TIKTOK-ORIGIN-001` 为 high（4743 未提供 US 市场所需原产地数据，属于地区数据差异，不是规则误用）。
- T78（TH，含品牌/价格/认证/OCR/图片尺寸）页面显示 applied 13 / skipped 6 / not_applicable 11、平台分 94；差异来自补充数据源，不是规则版本回退。
- 不适用规则继续单列，不计入 platform score；不把 skipped 计为通过。

## 6. 前端分类与数据来源说明

- 合规页将 skipped 拆为“人工复核 / 缺数据（可补）/ 未实现”，每组有计数徽章、明细和 `人工未提供` 标签，并明确“仅提示，不参与导出闸门”。
- 合规页与新建页均展示“数据来源说明（自动 / 人工）”：图片宽高自动、属性来自第 2 步、价格/品牌/认证/OCR 来自新建表单；视觉分析、自动 OCR、历史价、市场参考价、活动记录、店铺/联系方式暂无法自动获取或未落库。
- 截图：
  - [t83-01-skipped-groups.png](<../交付文档/screenshots/tiktok-rules/t83-01-skipped-groups.png>)：T78 TH，人工复核 6 / 缺数据 0 / 未实现 0。
  - [t83-02-skipped-groups-4743.png](<../交付文档/screenshots/tiktok-rules/t83-02-skipped-groups-4743.png>)：4743 ID，人工复核 10 / 缺数据 4 / 未实现 1，ORIGIN-003 pass。

## 7. 三品类、通用 8 条与导出回归

- 通用检查仍为 8 条；平台规则 advisory，不影响通用 `score`、`export_allowed`。
- 导出实测（POST `/generations/{id}/export`）：
  - IMG_4743：200，约 32.8 MB（23 文件）
  - IMG_4733：200，约 15.2 MB（20 文件）
  - P0 文胸 E2E：200，约 11.2 MB（19 文件）
  - IMG_4744：409 `当前合规分 85，需 100 分才能导出`（既有预期阻断，不是平台规则导致）
- 三品类合规/确认/套图/导出主链路未被平台层改写；与 t78 相同，平台字段仅附加输出。

## 8. 自动化与静态检查

| 命令 | 结果 |
|---|---|
| `cd apps/api && uv run pytest -q` | **198 passed**, 2 warnings in 25.37s |
| `cd apps/api && uv run ruff check --select F401,F821,F841,E9 .` | All checks passed |
| `cd apps/web && pnpm lint` | 0 errors |
| `cd apps/web && pnpm exec tsc --noEmit` | 0 errors |
| `cd apps/web && pnpm build` | 成功（20 路由） |
| `git diff --check` | 通过（0） |

## 9. 残留限制与开 A 判断

### 已解决

- 普通服装不再因 `TIKTOK-ORIGIN-003` 缺认证误报 high；受管制品类仍提示且认证补齐后 pass。
- 无视频/无促销不再被强制要求不相关数据；视频规则对空视频 pass、缺视频数据 skipped。
- 旧图片缺宽高、缺价格字段等明确归“缺数据（可补）”，无法自动获取的字段明确“人工未提供”，不再伪装 pass。
- 六地区矩阵、三品类、通用 8 条、导出闸门均回归通过。

### 仍有限制

1. **视觉分析、自动 OCR、店铺/联系方式、历史价/市场参考价/活动记录**仍无自动数据源，保留人工复核或 skipped；这是数据采集边界，不是本次 ORIGIN-003 误报/分类缺陷。
2. `TIKTOK-COMPOSITION-003` 规则未实现，始终以“未实现”分组展示，不参与判定。
3. 平台层仍为 **advisory**，未切换硬导出闸门（t79 范围）。
4. 地区差异、视频大小上限等规则表 pending 项仍按 t75/t76 约定保留，不伪造官方结论。
5. 本验收中的 T78 测试产品为“文胸”样衣复制男裤文案，仅用于平台数据源/跳过分类；其通用 85 分不作为通用回归基准，通用回归以 4743/4733/文胸 P0 为基准。

### 开 A 前置条件

- **满足开 A 的前置条件**（按 t81/t82/t83 的验收口径）：ORIGIN-003 误报已修复，skipped 分类与人工未提供说明已落地，六地区矩阵与三品类/导出回归通过。
- 如果开 A 的定义额外要求“所有 skipped 归零、视觉/OCR/店铺数据全自动”，则当前**不满足**——这些仍为人工复核或未实现；需另行接入数据源或明确 A 阶段的人工流程。

## 10. 证据索引

- T78 TH skipped 分类截图：`docs/交付文档/screenshots/tiktok-rules/t83-01-skipped-groups.png`
- 4743 ID skipped 分类 + ORIGIN-003 pass 截图：`docs/交付文档/screenshots/tiktok-rules/t83-02-skipped-groups-4743.png`
- t81/t82 既有证据：`docs/平台规则/TikTok-Shop-数据源收口.md`、`docs/交付文档/screenshots/tiktok-region/`、`docs/交付文档/screenshots/tiktok-rules/` 中 08–12。
- 本轮未修改业务代码；仅新增本报告与 2 张验收截图。
