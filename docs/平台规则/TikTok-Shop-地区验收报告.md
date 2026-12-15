# TikTok Shop 地区过滤与 skipped 数据源验收报告（t78）

> 历史快照（t78，2026-12-14）：当时规则 schema 1.1.0 / 40 个 data_requirements；当前 t118 已更新为 schema 1.4.0 / 44 个 data_requirements（见 `docs/修复-P1-规则.md`），本文中的 1.1.0 版本号为历史验收记录。

- 验收日期：2026-12-14
- 验收对象：当前工作区（t76 后端 + t77 前端，均未 commit）
- 规则源：`apps/api/app/data/platform_rules/tiktok.rules.json`（schema 1.1.0，27 active + 3 supplemental + 1 retired）
- 规则版本：`tiktok-1.1.0-2026-12-14`
- 平台层语义：advisory（附加提示，不参与通用 8 条合规分与导出闸门）
- 环境：API `127.0.0.1:8000`、Web `127.0.0.1:3000`
- 浏览器：已用现有 `ops_e2e` 会话；新建页切换市场用 DOM change 验证；合规页截图使用真实 API 数据。

## 1. 结论

**通过（有限制）**。

- 地区过滤、六地区差异、skipped 三态语义、数据源字段落库/自动提取、视频空值语义、三品类与通用/导出回归均通过。
- skipped 的 **reason、缺失字段、中文说明** 在 API 与合规页均正确显示，且明确“未判定不算通过”。
- 限制与残留：
  1. `TIKTOK-ORIGIN-003` 的规则 `missing_data_semantics.certifications=hit` 对非食品/美妆/保健品类（如文胸/女裤/男裤）也会在 ID 判 high，尽管 `required_by_category` 只列了食品/保健品/化妆品；与规则自身条件口径不一致，建议规则确认是否按 `garment_type` 收窄（当前平台层 advisory，不阻断导出）。
  2. 价格历史/市场参考/活动记录、店铺资料、图片/视频视觉分析、视频采集仍未接入；对应规则继续 skipped（明细见第 3 节）。
  3. OCR 只能手动输入（`Product.ocr_text`），未接自动 OCR；`image.visual_analysis` 只保留过渡字段。
  4. 地区/认证法规仍有 pending（PC-002/PC-005/PC-006/PC-007/PC-008），平台层不宣称 SEA 通用。
  5. 视频 5MB 为保守上限；规则/UI 已明确与官方 100MB/20MB 口径冲突，未伪造 official。

## 2. 六地区矩阵（同一文案）

方法：复制 `IMG_4743`（男裤）同一份 active generation 的 content，创建 6 个不同 `market_region` 的 generation，经 `POST /api/v1/generations/{id}/compliance` 逐一评估。均返回 `platform=tiktok`、`rules_version=tiktok-1.1.0-2026-12-14`。

| 地区 | applied | skipped | not_applicable | platform_score | 关键差异 |
| --- | ---: | ---: | ---: | ---: | --- |
| ID | 11 | 16 | 3 | 79 | 唯一应用 `SIZE-001/002/003`、`ORIGIN-002/003`、`CLAIM-EFFICACY-002/003`；`not_applicable` = COMPOSITION-003、ORIGIN-001、TITLE-FORMAT-001 |
| TH | 6 | 13 | 11 | 94 | 应用 COMPOSITION-001、IMAGE-003、ABSOLUTE-002、PROMO-001、TITLE-002、DESC-001；SIZE/ORIGIN/US 规则不适用 |
| MY | 7 | 13 | 10 | 94 | 在 TH 基础上仅多 `TITLE-FORMAT-001`（≥25 字符） |
| VN | 6 | 13 | 11 | 94 | 同 TH |
| PH | 6 | 13 | 11 | 94 | 同 TH；PH 通用指南日期未确认属规则来源限制，不伪造日期 |
| US | 2 | 1 | 27 | 85 | 仅 `ORIGIN-001`、`TITLE-FORMAT-002`；skipped 仅 `COMPOSITION-003`（`rule_not_implemented`） |

核对点：

- 规则只在 `regions_applicable` 包含该地区时产出检查项；不适用规则进入 `rules_not_applicable`，不产出 pass、不计平台分。
- `TIKTOK-IMAGE-004`（视频上限/5MB 保守值）在缺视频时进入 skipped，不误报 hit；显式 `videos=[]` 时 pass；6MB 时 warn（见第 3 节）。
- `TIKTOK-IMAGE-002` 已退役，未出现在任何地区的 applied/na。
- 单条重检：`TIKTOK-SIZE-001` 在 TH 返回 `applicable=false, skipped=false`；`TIKTOK-IMAGE-005` 返回 `applicable=true, skipped=true, missing_fields=['image.visual_analysis']`；`TIKTOK-PROMO-002` 返回 skipped + `['pricing.market_reference','pricing.historical_price']`；`TIKTOK-IMAGE-001` 在新图商品 TH 返回 pass。

## 3. skipped 数据源语义核对

### 3.1 旧图 vs 新图

- 旧图（4743/4733/4744 等 t76 之前的数据）：`ProductImage.width_px/height_px = NULL`。ID 基础矩阵中 `TIKTOK-IMAGE-001` 等依赖图片宽高的规则进入 skipped，`missing_fields` 包含 `image.width`/`image.height`，不伪造 pass。
- 新上传图（t78 测试商品 `T78地区数据源-泰国`，上传 `IMG_4743.jpeg`）：`POST /products/{id}/images` 返回并落库 `width_px=1290, height_px=952`，回读一致；`TIKTOK-IMAGE-001` 在 TH pass；`TIKTOK-IMAGE-003` 因非方形 warn（1290×952）。
- 自动提取落库：上传返回 `width=1290, height=952`，刷新后 `GET /products/{id}/images` 仍保留；生成图宽高路径由 t76 单测覆盖。

### 3.2 数据源字段与规则效果

测试商品（API 创建，`market_region=TH`）：

```json
{
  "brand": "UTO",
  "brand_authorized": true,
  "brand_authorization_document": "AUTH-TH-001",
  "price": 590,
  "sale_price": 490,
  "shipping_fee": 0,
  "tax": 35,
  "currency": "THB",
  "certifications": ["GOTS 认证"],
  "ocr_text": "Composition: 92% Polyester 8% Spandex"
}
```

- 创建响应与 `GET /products/{id}` 均返回上述值；浏览器刷新后保持（市场徽章“市场 泰国 TH”与合规页目标市场一致）。
- 品牌授权：有 `brand/brand_authorized/document` 时 `TIKTOK-IP-002` pass；旧 4743 无品牌字段时 `IP-002` 在 TH 进入 skipped（缺 `brand.name` 等）。
- 认证：ID 下 `TIKTOK-ORIGIN-003` 缺 `certifications` 为 high；提供 `certifications` 后 pass；提供 GOTS 也能过，原因是 current evaluator 只检查是否有证明材料（规则 `required_by_category` 中的食品/化妆品证照未按品类收窄，见限制 1）。
- OCR：设置 `ocr_text="Contact us on WhatsApp"` 后，TH 的 `TIKTOK-IP-003` 由 pass 变 high；恢复原 OCR 后回到 pass。证明 `image.ocr_text` 实际参与规则。
- 价格：`currency/price/sale_price/shipping_fee/tax` 已落库；`TIKTOK-PROMO-002` 仍因缺 `pricing.market_reference`、`pricing.historical_price` 进入 skipped；`TIKTOK-PROMO-003` 因缺 `pricing.historical_price`、`pricing.activity_record` 进入 skipped。未伪造价格合规。
- 图片视觉分析：`TIKTOK-IMAGE-005/006/007/008`、`TIKTOK-IP-001` 因缺 `image.visual_analysis`/`video.visual_analysis` 进入 skipped。

### 3.3 视频空值 vs 缺失 vs 超限

对同一 TH 生成内容修改 `content.videos`（其余字段不变）：

| 场景 | `TIKTOK-IMAGE-004` 结果 | 说明 |
| --- | --- | --- |
| 无 `videos` 字段、无 `video_meta`（缺数据） | skipped | 缺 `video.list/video.count/video.size_bytes`，不算通过 |
| `videos=[]`（明确无视频） | pass | 条件不适用；视频规则不要求额外数据，不算伪造 |
| `videos=[{size_bytes: 2MB}]` | pass | ≤ 1 个且 ≤ 5MB |
| `videos=[{size_bytes: 6MB}]` | warn | 超过保守 5MB；message 明确 5MB 与 100MB/20MB 官方冲突（PC-002/PC-007） |

### 3.4 TH 实际 skipped 明细（9 项）

`T78地区数据源-泰国` active generation 的 `rules_skipped_details`：

| rule_id | reason | missing_fields |
| --- | --- | --- |
| TIKTOK-IMAGE-004 | missing_data | `video.list`, `video.count`, `video.size_bytes` |
| TIKTOK-IMAGE-005 | missing_data | `image.visual_analysis` |
| TIKTOK-IMAGE-006 | missing_data | `image.visual_analysis` |
| TIKTOK-IMAGE-007 | missing_data | `image.visual_analysis`, `video.list`, `video.visual_analysis` |
| TIKTOK-IMAGE-008 | missing_data | `image.visual_analysis` |
| TIKTOK-PROMO-002 | missing_data | `pricing.market_reference`, `pricing.historical_price` |
| TIKTOK-PROMO-003 | missing_data | `pricing.historical_price`, `pricing.activity_record` |
| TIKTOK-IP-001 | missing_data | `image.visual_analysis`, `video.visual_analysis` |
| TIKTOK-IP-003 | missing_data | `store.name`, `store.contact_links` |

- 全部 `detail` 为中文“缺少必需数据：…；暂无法自动判定，已转人工复核（不是通过）。”
- 旧 4743 在 ID 的 16 项 skipped 还包含 `image.width`/`image.height`（旧图无宽高）、`brand.name/brand.authorized/brand.authorization_document`（无品牌数据）、OCR/视觉/视频/价格历史等；详见第 2 节矩阵结果。
- 所有 skipped 均未计入 `rules_applied`，平台分只计算 applied；advisory 不参与通用 8 条/导出。

## 4. 前端交互验收

1. `/start`：目标市场默认 **印尼（ID）**，币种默认 `IDR`；切换 `US` 后币种自动变 `USD`，切回 `ID` 变回 `IDR`（DOM 实测：before `{ID, IDR}` → after `{US, USD}`）。
2. 新建页“平台数据源（可选）”字段：标价/促销价/运费/税费/币种、认证、品牌、授权状态、授权文件、OCR；空值提示“未填=未提供”。见 `t78-01-start-id.png`。
3. 合规页：
   - 目标市场徽章/元信息正确：TH 页面显示“市场 泰国 TH / 目标市场 泰国 TH / tiktok-1.1.0-2026-12-14”。
   - TH：平台 94 分，已判 10 项 · 未判定 9 项；skipped 列表显示中文缺失字段（“视频列表/视频大小/图片视觉分析/市场参考价/历史价/店铺名/联系方式”等）+ reason + detail；`rules_not_applicable` 11 项单列“不计分，也不算通过”。见 `t78-02-th-compliance.png`、`t78-03-th-skipped.png`。
   - US（现有 `地区合规测试-印尼`，市场已改 US）：平台 85 分，已判 2 项 · 未判定 1 项，skipped 仅 `TIKTOK-COMPOSITION-003`（规则未实现），不适用列表 27 项；与 TH 明显不同。见 `t78-04-us-compliance.png`。
   - 通用合规与平台规则分栏展示；导出闸门只看通用分。
4. 地区来源：合规页显示规则来源页面、生效日期与覆盖规则数（TH：3 个页面；US：2 个页面）。

## 5. 三品类与通用回归

- 全量 `cd apps/api && uv run pytest -q`：**195 passed, 2 warnings in 26.33s**。
- `ruff check --select F401,F821,F841,E9 .`：通过。
- `cd apps/web && pnpm lint`：通过；`pnpm exec tsc --noEmit`：通过；`pnpm build`：通过；`git diff --check`：通过。
- 通用 8 条与导出：
  - 男裤 4743：active generation 通用 100 分，`POST /generations/{gid}/export` → **200**（32,815,208 bytes）。
  - 女裤 4733：通用 100 分，export → **200**（13,967,646 bytes）。
  - 男裤 4744（成分“以洗护标签为准”，通用 85 分）：export → **409**“当前合规分 85，需 100 分才能导出”（业务闸门预期）。
- 通用 8 条规则/三品类流程未被 t76/t77 修改；t78 只读验收，未改业务代码。

## 6. 截图

目录：`docs/交付文档/screenshots/tiktok-region/`

- `t78-01-start-id.png`：新建页默认 ID + 目标市场 6 选项 + 平台数据源输入卡。
- `t78-02-th-compliance.png`：TH 合规页全貌（目标市场、规则版本、10 项 applied / 9 项 skipped / 11 项 not applicable）。
- `t78-03-th-skipped.png`：skipped 明细（中文缺失字段、reason、detail、不计通过）。
- `t78-04-us-compliance.png`：US 合规页（2 applied / 1 skipped / 27 not applicable）。

t77 已有截图保留：`01-new-product-region-data.png` … `07-us-skipped-reasons.png`。

## 7. 限制与建议

1. **P2（规则口径）**：`TIKTOK-ORIGIN-003` 的 `required_by_category` 仅列食品/保健品/化妆品，但 evaluator 对所有品类在缺 `certifications` 时按 hit；ID 文胸/女裤/男裤会误报 high（如 4743 ID 平台 79 分）。建议规则或 evaluator 按 `product.garment_type` 收窄；当前仅影响 advisory 平台分，不影响导出。
2. **数据源未接全**：价格历史/市场参考/活动记录、店铺名/联系方式、图片/视频视觉分析、视频元数据未接入；对应规则永远 skipped（已列出原因）。后续接入时请保持“缺失不可伪造 pass”。
3. **OCR 手动**：只有手动 `ocr_text`，没有自动 OCR；`image.visual_analysis` 仍为空。手动 OCR 已验证会触发 `TIKTOK-IP-003`。
4. **地区差异**：VN/PH 的认证/尺码/原产地细则未逐国抓取；PH 通用指南无日期；视频大小官方冲突保留 pending；平台层不宣称 SEA 通用。
5. **测试数据说明**：`T78地区数据源-泰国` 为文胸品类但复用了男裤 4743 文案，因此通用合规 85 分不属于通用回归样本；通用/导出回归应以 4743/4733/4744 的 100/100/85 与 200/200/409 为准。`地区合规测试-印尼` 的市场已按 t77 为 US，本报告 US 页即使用它。
