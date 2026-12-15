# TikTok Shop 地区矩阵与 skipped 数据源契约

- 版本：1.4.0（对应 `tiktok.rules.json` schema_version 1.4.0）
- 平台：TikTok Shop；重点地区：ID / TH / MY / VN / PH；US 仅作参照
- 最近核实：2026-12-14
- 适用规则：[tiktok.rules.json](./tiktok.rules.json)（与 `apps/api/app/data/platform_rules/tiktok.rules.json` 同步）
- 相关文档：[TikTok-Shop-规则表.md](./TikTok-Shop-规则表.md)、[TikTok-Shop-调研报告.md](./TikTok-Shop-调研报告.md)、[TikTok-Shop-后端接入.md](./TikTok-Shop-后端接入.md)
- 说明：本文件是“规则表 + 数据契约”的前置定义；后端当前实现状态见第 6 节，规则与实现一致性见 `docs/修复-P1-规则.md`。

## 1. 结论摘要

- 规则文件 `schema_version=1.4.0`：**27 条 active rules + 1 条 retired rule + 3 条 supplemental_checks**，覆盖现有 8 类；另有 **44 个 data_requirements**、**21 个来源**。
- 五国通用商品指南（S02/S12/S18/S20/S21）口径一致：图片 ≥600×600、主图纯色背景（白色推荐）、商品占画面 ≥60%、彩色、高清不模糊/像素化、未被贴纸/水印遮挡、最多 9 张方图、最多 1 个视频。
- 原 t69 的 6 项待确认已处理：PC-001、PC-003、PC-004 已解决；PC-002、PC-005、PC-006 保留 pending；新增 PC-007（五国视频大小口径冲突）、PC-008（PH 通用指南未显示 Updated at）。
- **视频大小冲突未硬写为官方确认值**：五国通用指南写 5MB，ID/MY/PH/TH 商品标题页写 100MB，MY Add & Manage 另写 20MB。规则 `TIKTOK-IMAGE-004` 采用最保守的 **5MB**（warn），并在 `PC-002/PC-007` 保留 pending；不得把 5MB 宣称为唯一官方上限。
- 旧 TH 2022 页（S13，800×800、纯白背景）被 S18（2026-12-09）和 S19（2026-12-10）取代：`TIKTOK-IMAGE-002` 移入 `retired_rules`，TH 图片规则走 `TIKTOK-IMAGE-001`（600×600）。
- 每条 active rule / supplemental_check 已带 `requires_data`、`missing_data_semantics`、`missing_data_note`；可选空值场景（无视频、无品牌、无宣称等）在 `empty_data_semantics` 说明，原则是**缺字段不得伪造 pass**。
- 后端实现状态（`apps/api/app/services/platform_rules.py`，2026-12-15 t118）：已按 `regions_applicable` 过滤，地区不适用规则记入 `rules_not_applicable`；已读取 `requires_data`、`missing_data_semantics`/`empty_data_semantics`，缺数据规则进入 `rules_skipped` 并附 `rules_skipped_details`，单条 `evaluate_platform_rule` 也明确返回 `skipped=True`；视频“数据源缺失”与“显式 `videos=[]`”已分开；ORIGIN-003 已实现证书有效性、必需 token、claim_pattern 与证据校验。

## 2. 区域矩阵

### 2.1 五国 + US 参照（核对 S01–S21）

| 项目 | ID | TH | MY | VN | PH | US（参照） |
| --- | --- | --- | --- | --- | --- | --- |
| 通用商品指南 | S02，2026-12-10 | S18，2026-12-09 | S20，2026-03-16 | S12，2026-12-09 | S21，页面未显示 Updated at | S14/S15，2026-12-13 / 2026-06-26 |
| 商品标题页 | S01，2026-12-10 | S19，2026-12-10 | S09，2026-12-10 | 未单独抓取（通用指南 4.1 覆盖） | S11，2026-12-10 | US Product Listing Policy |
| 图片最小尺寸 | 600×600 | 600×600（旧 800×800 已退役） | 600×600 | 600×600 | 600×600 | 600×600 |
| 主图背景 | 纯色，白色推荐 | 纯色，白色推荐 | 纯色，白色推荐 | 纯色，白色推荐 | 纯色，白色推荐 | US 另见 Apparel 纯白要求（未并入 SEA） |
| 主图商品占比 | ≥60% | ≥60% | ≥60% | ≥60% | ≥60% | SEA 通用口径 |
| 彩色/高清/不同角度 | 是 | 是 | 是 | 是 | 是 | 是 |
| 图片数量/方形/主图 | ≤9、方图、主图正面完整不裁切 | 同左 | 同左 | 同左（S12 4.5） | 同左 | 同左 |
| 视频数量 | ≤1 | ≤1 | ≤1 | ≤1 | ≤1 | ≤1 |
| 视频大小 | 指南 5MB / 标题页 100MB → 采用 5MB，pending（PC-007） | 指南 5MB / 标题页 100MB → 采用 5MB，pending（PC-007） | 指南 5MB / 标题页 100MB / Add & Manage 20MB → 采用 5MB，pending（PC-002/PC-007） | 指南 5MB（标题页未抓取） | 指南 5MB / 标题页 100MB → 采用 5MB，pending（PC-007） | 5MB（参照） |
| 标题基本要求 | 禁营销/促销、卖家 URL/名称、TikTok/其他平台引用；品牌须授权 | 同左 | 同左（另有 ≥25 字符补充检查） | S12 4.1 覆盖 | 同左 | 已覆盖 |
| 描述 | ≥30 词；描述与真实商品一致 | 同左 | 同左 | 同左 | 同左 | 同左 |
| 功效/绝对化/促销/IP | S02 通用指南 + S06/S07 专门页 | S18 通用指南 | S20 通用指南（2026-03-16） | S12 通用指南 | S21 通用指南（日期未显示，PC-008） | US 政策参照 |
| 成分/尺码/原产地/认证 | ID 有专门页（S03/S05/S06）；其余 SEA 未逐国核对 | 未逐国核对 | 未逐国核对 | 未逐国核对 | 未逐国核对 | US S14/S15 仅作参照 |
| 价格/促销 | S04 Pricing Guidelines | S18 价格章节 | S20 价格章节 | S12 价格章节 | S21 价格章节 | 仅部分 |
| 受管制品类认证 | ID 有 S03 证书规则 | 待核实 | 待核实 | 待核实 | 待核实 | US 参照 |

**地区限制（必须保留）**：

1. `VN`（越南）和 `PH` 的部分本地法规、认证、尺码表、原产地细则未逐国抓取；`TIKTOK-SIZE-*`、`TIKTOK-ORIGIN-*` 仍主要基于 ID/US，不能视为 SEA 通用。
2. `TIKTOK-IMAGE-006` 仅采用五国通用指南“商品不得被遮挡（模糊/像素化、贴纸/水印）”；旧 TH 2022 页的 TH 额外“文字叠加”表述不再保留，避免用超期页面扩展 TH 规则。
3. 价格类 `TIKTOK-PROMO-002/003` 的五国适用性依据各国通用指南的价格章节；异常价格行为（异常高低价、短时大幅波动、异常运费）的完整清单目前只有 ID S04 逐条核对，MY/PH/TH/VN 的完整“有害定价”条款仍是人工待确认项。
4. US 的纯白主图、分层成分、原产国举例、材质宣称等细节只作为 `US` 规则或 `additional_sources`；**不自动扩展到 SEA**（PC-006）。

### 2.2 t69 六项待确认的处理结果

| 编号 | 状态 | 结论/处理 |
| --- | --- | --- |
| PC-001 TH 页面时效 | resolved | S18（2026-12-09）与 S19（2026-12-10）取代 TH 2022 旧页 S13；旧页不再作为现行规则来源，`TIKTOK-IMAGE-002` 退役；TH 图片 600×600、60%、彩色、主图纯色（白色推荐）。 |
| PC-002 MY 视频 100MB vs 20MB | pending | MY 现出现三份官方口径：S20 指南 5MB、S09 标题页 100MB、S10 Add & Manage 20MB；规则采用保守 5MB，保留 pending，以后台提示/客服确认。 |
| PC-003 TH 图片 60% 与彩色 | resolved | S18/S19 明确 ≥60%、彩色、主图纯色（白色推荐）；`TIKTOK-IMAGE-005` 已统一五国口径。 |
| PC-004 MY/PH 的 claim/absolute/promo/IP | resolved | S20（MY）、S21（PH）通用指南与 ID/TH/VN 同模板，覆盖 3.1.2/3.1.4/3.1.5/3.8/3.9/4.1/4.4；相关规则 `regions_applicable` 已扩展为五国。 |
| PC-005 SEA 产地/尺码/认证法规差异 | pending | 仍未逐国核对；`ORIGIN`/`SIZE_CHART` 不扩到 MY/PH/TH/VN。 |
| PC-006 US 规则是否适用于 SEA | pending | US-only 细节不自动扩展到 SEA。 |
| PC-007（新增）五国视频大小冲突 | pending | 五国通用指南均 5MB；ID/MY/PH/TH 标题页 100MB；MY Add & Manage 20MB；`TIKTOK-IMAGE-004` 用保守 5MB（warn），不得伪造 official。 |
| PC-008（新增）PH 通用指南日期未显示 | pending | S21 无 Updated at；PH 新扩展规则的生效日期待确认，规则主日期沿用其原始来源日期，不能把 PH S21 写成已确认日期。 |

> 说明：`pending_confirmations` 共 8 条（3 resolved、5 pending）。只有 `status=pending` 的事项不得升级为 official；`confidence` 仅允许 `official` / `interpreted`（补充检查另有 `supplemental` 取值，依据现有测试），不得写 `pending` 作为 confidence。

## 3. 数据源字段契约（`requires_data`）

### 3.1 missing 与 empty 的定义

- **missing**：字段未接入、未采集或值为 `null`；**empty**：系统明确采集到空值（如 `videos=[]`、`images=[]`、`brand.name=''`、无宣称）。
- missing 不得当作 empty，更不能直接当作 pass；只有规则显式声明“该字段为空即合规”（如无视频、无品牌、无宣称）时，empty 才可 `pass`。
- 评估顺序（与 JSON `missing_data_policy.evaluation_order` 一致）：
  1. 已采集字段先执行检查；已确认的 `hit` 不得因其他字段缺失降级。
  2. 未命中且任一 required 字段缺失：条件式规则触发条件不成立（无宣称/无品牌/无视频等）按 `empty_data_semantics` 返回 `pass`；否则按 `missing_data_semantics` 返回 `skipped` 或 `hit`。
  3. 全部 required 字段可用且未命中才允许 `pass`。
  4. 多个 required 字段状态不同：`hit > skipped > pass`（条件式规则按第 2 条）。
- 现有后端（`platform_rules.py`）已读取 `requires_data`/`missing_data_semantics`，并保留该契约作为规则文件顶层口径；缺字段不得推断为通过，单条与批量评估使用同一语义。

### 3.2 数据字段落点与来源

| data_id | 当前状态 | 落点（storage.target / path / change） | 来源 | empty_semantics / 备注 | notes |
| --- | --- | --- | --- | --- | --- |
| `content.title` | available | Generation.content / `title` / existing | 由现有生成任务写入 Generation.content（JSONB） | 空字符串/字段缺失表示生成本身没有该字段；要求必填的规则按 hit 处理，其余规则跳过，不得当作已满足。 | — |
| `content.description` | available | Generation.content / `description` / existing | 由现有生成任务写入 Generation.content（JSONB） | 空字符串/字段缺失表示生成本身没有该字段；要求必填的规则按 hit 处理，其余规则跳过，不得当作已满足。 | — |
| `content.bullets` | available | Generation.content / `bullets` / existing | 由现有生成任务写入 Generation.content（JSONB） | 空字符串/字段缺失表示生成本身没有该字段；要求必填的规则按 hit 处理，其余规则跳过，不得当作已满足。 | — |
| `content.keywords` | available | Generation.content / `keywords` / existing | 由现有生成任务写入 Generation.content（JSONB） | 空字符串/字段缺失表示生成本身没有该字段；要求必填的规则按 hit 处理，其余规则跳过，不得当作已满足。 | — |
| `content.fabric` | available | Generation.content / `fabric` / existing | 由现有生成任务写入 Generation.content（JSONB） | 空字符串/字段缺失表示生成本身没有该字段；要求必填的规则按 hit 处理，其余规则跳过，不得当作已满足。 | — |
| `content.care` | available | Generation.content / `care` / existing | 由现有生成任务写入 Generation.content（JSONB） | 空字符串/字段缺失表示生成本身没有该字段；要求必填的规则按 hit 处理，其余规则跳过，不得当作已满足。 | — |
| `content.size_chart` | available | Generation.content / `size_chart` / existing | 由现有生成任务写入 Generation.content（JSONB） | 空字符串/字段缺失表示生成本身没有该字段；要求必填的规则按 hit 处理，其余规则跳过，不得当作已满足。 | — |
| `product.garment_type` | available | Product / existing | 商品建档时由用户/规则识别写入 | 空值按该品类不适用的规则处理；需要类型判断的规则 skipped。 | — |
| `product.attributes` | available | Product / existing | 商品建档时写入（含 items、size_chart 等） | 空对象/空键按字段缺失处理。 | — |
| `product.attributes.material` | partial | Product / `items.material` / existing | 商品建档/上传时由用户填写，或从商品属性同步 | 无材质值时材质宣称一致性规则 skipped；不得用生成文本回填。 | — |
| `product.attributes.origin_country` | partial | Product / `items.origin_country / country_of_origin` / existing | 商品属性录入或卖家中心属性同步 | 无值时原产国规则按 hit（要求字段未填）；无法确认来源时 skipped。 | — |
| `product.attributes.imported_goods` | partial | Product / `items.imported_goods` / existing | 商品属性录入（ID 站 Imported Goods 字段） | 无值时规则 skipped，不用原产国自动推导为官方字段。 | — |
| `skus.sizes` | partial | new_table / create_table | 商品建档/卖家后台 SKU 同步；当前仅 Generation.content.skus 中可能临时出现 | 无 SKU 数据时跨字段一致性规则 skipped。 | — |
| `image.list` | available | ProductImage / existing | 上传商品图片、AI 套图/模特图生成完成后写入 ProductImage；无 ProductImage 时后端暂用 Product.image_url 作为单张主图 | 显式 images=[]：IMAGE-003 hit（无主图），IMAGE-001/005/006/007 skipped；字段为 null/未接入：skipped。 | — |
| `image.width` | missing | ProductImage / add_column | 上传图片时读取图片头（PIL/Sharp 等）；AI 套图/模特图生成完成后读取产物尺寸写回；历史图片需回填任务 | 空值/0 视为 missing；不得估算。 | — |
| `image.height` | missing | ProductImage / add_column | 上传图片时读取图片头；AI 套图/模特图生成完成后读取产物尺寸写回；历史图片需回填任务 | 空值/0 视为 missing；不得估算。 | — |
| `image.ocr_text` | missing | new_table / create_table | 图片视觉/OCR 管线（新任务）对上传图与生成图执行 OCR 后写入 | OCR 未接入/图文为空：依赖 OCR 的规则 skipped；文本规则已命中时仍可 hit，但不得据此 pass。 | 现有 platform_rules.py 的 images.text 恒为 None，不能把 None 当空文本通过。 |
| `image.visual_analysis` | missing | new_table / create_table | 视觉/多模态模型或人工审核管线对每张图片生成；需保存模型版本与分析时间 | 未分析：IMAGE-005/006/007 skipped；不得用文件名/图片 URL 猜测画面内容。 | — |
| `video.list` | missing | new_table / create_table | 卖家上传视频/生成视频任务完成后写入；Generation.content 可保留投影 | 显式 videos=[]（无视频）：IMAGE-004 pass；字段为 null/未接入：skipped。 | — |
| `video.count` | missing | new_table / derive_count | 由 product_videos 行数计算 | 明确 0 条 → 无视频，IMAGE-004 pass；数据源未接入 → skipped。 | — |
| `video.size_bytes` | missing | new_table / create_table | 上传/生成视频时读取文件元数据 | 无视频 → 不检查；有视频但 size_bytes 缺失 → skipped。 | — |
| `video.visual_analysis` | missing | new_table / add_column | 视频抽帧后视觉/多模态分析或人工审核；保存模型版本和时间 | 未分析：IMAGE-007、IP-001 涉及视频的子检查 skipped；不得判 pass。 | — |
| `pricing.currency` | missing | new_table / create_table | 卖家后台/价格表导入；region 决定默认币种 | 价格字段未接入为 missing；无价格数据时 PROMO-002/003 skipped，不得把缺失当价格合规。 | — |
| `pricing.list_price` | missing | new_table / create_table | 卖家后台/价格表导入 | 价格字段未接入为 missing；无价格数据时 PROMO-002/003 skipped，不得把缺失当价格合规。 | — |
| `pricing.sale_price` | missing | new_table / create_table | 卖家后台/价格表导入 | 价格字段未接入为 missing；无价格数据时 PROMO-002/003 skipped，不得把缺失当价格合规。 | — |
| `pricing.shipping_fee` | missing | new_table / create_table | 卖家后台/运费模板同步 | 价格字段未接入为 missing；无价格数据时 PROMO-002/003 skipped，不得把缺失当价格合规。 | — |
| `pricing.tax` | missing | new_table / create_table | 卖家后台/结算同步 | 价格字段未接入为 missing；无价格数据时 PROMO-002/003 skipped，不得把缺失当价格合规。 | — |
| `pricing.historical_price` | missing | new_table / create_table | 价格变更历史表（product_price_history：product_id, region, price, recorded_at） | 价格字段未接入为 missing；无价格数据时 PROMO-002/003 skipped，不得把缺失当价格合规。 | — |
| `pricing.activity_record` | missing | new_table / create_table | 促销活动表（product_promotions：product_id, region, activity_id, start_at, end_at, price） | 价格字段未接入为 missing；无价格数据时 PROMO-002/003 skipped，不得把缺失当价格合规。 | — |
| `pricing.market_reference` | missing | new_table / create_table | 市场价采集/平台参考价接口；需注明采集时间和地区 | 价格字段未接入为 missing；无价格数据时 PROMO-002/003 skipped，不得把缺失当价格合规。 | — |
| `certifications` | missing | new_table / create_table | 卖家上传证书、Seller Center 资格中心同步或商品属性导入 | 无证书数据：受管制品类 ORIGIN-003 按 hit/high；普通品类无宣称 pass；有 BPOM/HALAL 等宣称但无有效证据 high；证书须在有效期内且匹配 token。 | — |
| `qualifications` | missing | new_table / create_table | 卖家上传/资格中心同步；evidence_type=qualification | 无数据：有资质宣称时 skipped，不判虚假；无宣称时 pass。 | — |
| `test_reports` | missing | new_table / create_table | 卖家上传；evidence_type=test_report | 无数据：有性能/材质宣称时 skipped，不判虚假。 | — |
| `award_documents` | missing | new_table / create_table | 卖家上传；evidence_type=award | 无数据：有获奖宣称时 skipped，不判虚假。 | — |
| `authorization_documents` | missing | new_table / create_table | Seller Center Qualification Center 的品牌授权文件，或卖家上传；同时可关联 product_brand_authorizations.document_url | 无数据：有品牌/版权/代言宣称时 skipped；无宣称时 pass。 | — |
| `brand.name` | missing | new_table / create_table | 商品建档/卖家后台品牌字段 | 空字符串（明确未使用品牌）：IP-002 pass；字段未接入/null：skipped。 | — |
| `brand.authorized` | missing | new_table / create_table | Seller Center Qualification Center Brand Authorization 或卖家上传后后台核验 | 未核验：有品牌名时 skipped，不得当已授权。 | — |
| `brand.authorization_document` | missing | new_table / create_table | Qualification Center 下载/卖家上传；记录授权地区与有效期 | 无文件：有品牌名时 skipped；无品牌时 pass。 | — |
| `store.name` | missing | new_table / create_table | 商家入驻/店铺设置同步 | 无店铺数据：IP-003 的卖家名匹配子检查 skipped；不得用商品标题猜卖家名。 | — |
| `store.contact_links` | missing | new_table / create_table | 商家入驻资料/店铺设置同步；二维码需单独登记（qr_code_url） | 无店铺数据：IP-003 的站外联系/卖家名匹配子检查 skipped；仅文本命中仍可 hit。 | — |

**落点汇总**：

- **Generation.content（现有）**：`content.title/description/bullets/keywords/fabric/care/size_chart`，由现有生成任务写入；生成结果为空本身不是合规，必填规则按 hit，其余规则 skipped。
- **Product / Product.attributes（现有）**：`product.garment_type`、`product.attributes`、`product.attributes.material`、`product.attributes.origin_country`、`product.attributes.imported_goods`；`attributes` 为 JSONB，按 `items` 读取。
- **ProductImage（现有，需补列）**：`image.list` 由 ProductImage 行提供（无 ProductImage 时临时回退 `Product.image_url`）；`image.width`、`image.height` 需在上传/生成落盘时读取图片头并回填，历史图片需回填任务。
- **新表（缺失）**：`skus.sizes`、`image.ocr_text`、`image.visual_analysis`、`video.*`、`pricing.*`、`certifications`、`qualifications`、`test_reports`、`award_documents`、`authorization_documents`、`brand.*`、`store.*`。建议最小表/列设计见各 `source` 列；`video.count` 由 `product_videos` 行数派生，`image.width/height` 只做加列，不新建表。
- **当前模型事实**：`Product` 有 `id/sku/title/image_url/status/attributes/garment_type/market_region/dataset_type/owner_id/active_generation_id`，以及 `brand`/品牌授权、`price`/`sale_price`/`shipping_fee`/`tax`/`currency`、`certifications`、`ocr_text`、`visual_analysis`、`origin_country`/`imported_goods`、`price_history`/`market_reference_price`/`activity_record` 与卖家联系字段（可空，缺数据不伪造合规）；`Generation.content` 是 JSONB，可保存 `videos` 等投影；`ProductImage` 有 `image_url/filename/kind/source/sort_order/width_px/height_px/video_meta`（`width`/`height` 为别名；`video_meta` 为空表示未采集视频，不代表明确无视频）。项目仍没有独立 video/price/certifications/brand/store 表，相关字段当前落在 Product/ProductImage/JSONB 过渡列。

## 4. 每条规则的 skipped / pass 语义（`requires_data` + 缺字段处理）

| rule_id / check_id | 缺失时（`missing_data_semantics`） | 明确空值/条件不成立时（`empty_data_semantics`） |
| --- | --- | --- |
| `TIKTOK-COMPOSITION-001` | `content.fabric`=hit | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-COMPOSITION-002` | `content.title`=skipped；`content.description`=skipped；`content.fabric`=skipped；`product.attributes.material`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-COMPOSITION-003` | `content.fabric`=skipped；`product.attributes`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-SIZE-001` | `content.size_chart`=hit | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-SIZE-002` | `content.size_chart`=skipped；`product.garment_type`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-SIZE-003` | `content.size_chart`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-ORIGIN-001` | `product.attributes.origin_country`=hit | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-ORIGIN-002` | `product.attributes.origin_country`=skipped；`product.attributes.imported_goods`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-ORIGIN-003` | `certifications`=hit；`product.attributes`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-IMAGE-001` | `image.list`=skipped；`image.width`=skipped；`image.height`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-IMAGE-003` | `image.list`=skipped；`image.width`=skipped；`image.height`=skipped | `image.list`=hit（明确无图=缺主图） |
| `TIKTOK-IMAGE-004` | `video.list`=skipped；`video.count`=skipped；`video.size_bytes`=skipped | `video.list`=pass（明确 videos=[] = 无视频） |
| `TIKTOK-IMAGE-005` | `image.list`=skipped；`image.visual_analysis`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-IMAGE-006` | `image.list`=skipped；`image.visual_analysis`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-IMAGE-007` | `image.list`=skipped；`image.visual_analysis`=skipped；`video.list`=skipped；`video.visual_analysis`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-IMAGE-008` | `content.title`=skipped；`content.description`=skipped；`content.bullets`=skipped；`content.size_chart`=skipped；`product.attributes`=skipped；`product.garment_type`=skipped；`image.list`=skipped；`image.visual_analysis`=skipped；`skus.sizes`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-CLAIM-EFFICACY-001` | `content.title`=skipped；`content.description`=skipped；`content.bullets`=skipped；`image.ocr_text`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-CLAIM-EFFICACY-002` | `content.title`=skipped；`content.description`=skipped；`content.bullets`=skipped；`qualifications`=skipped；`test_reports`=skipped；`certifications`=skipped；`authorization_documents`=skipped | `claim`=pass（未发现宣称，不要求证据） |
| `TIKTOK-CLAIM-EFFICACY-003` | `content.title`=skipped；`content.description`=skipped；`content.bullets`=skipped；`image.ocr_text`=skipped；`product.attributes`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-ABSOLUTE-001` | `content.title`=skipped；`content.description`=skipped；`content.bullets`=skipped；`image.ocr_text`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-ABSOLUTE-002` | `content.title`=skipped；`content.description`=skipped；`content.bullets`=skipped；`image.ocr_text`=skipped；`certifications`=skipped；`qualifications`=skipped；`authorization_documents`=skipped；`award_documents`=skipped | `claim`=pass（未发现宣称，不要求证据） |
| `TIKTOK-PROMO-001` | `content.title`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-PROMO-002` | `pricing.currency`=skipped；`pricing.list_price`=skipped；`pricing.sale_price`=skipped；`pricing.shipping_fee`=skipped；`pricing.tax`=skipped；`pricing.market_reference`=skipped；`pricing.historical_price`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-PROMO-003` | `content.title`=skipped；`content.description`=skipped；`content.bullets`=skipped；`pricing.list_price`=skipped；`pricing.historical_price`=skipped；`pricing.activity_record`=skipped | `price_claim`=pass（未发现价格/比价宣称） |
| `TIKTOK-IP-001` | `content.title`=skipped；`content.description`=skipped；`content.bullets`=skipped；`image.ocr_text`=skipped；`image.visual_analysis`=skipped；`video.visual_analysis`=skipped；`authorization_documents`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-IP-002` | `brand.name`=skipped；`brand.authorized`=skipped；`brand.authorization_document`=skipped | `brand.name`=pass（明确未使用品牌） |
| `TIKTOK-IP-003` | `content.title`=skipped；`content.description`=skipped；`content.bullets`=skipped；`image.ocr_text`=skipped；`store.name`=skipped；`store.contact_links`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-TITLE-FORMAT-001` | `content.title`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-TITLE-FORMAT-002` | `content.title`=skipped | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |
| `TIKTOK-DESC-FORMAT-001` | `content.description`=hit | 未单独声明（按 `missing_data_policy` 第 4 条与对应规则 note 处理） |

**典型例子**：

- 无视频：`videos=[]` → `TIKTOK-IMAGE-004` 数量 0、大小不检查 → **pass**；`video.list` 未接入或 `size_bytes` 缺失 → **skipped**，不得当作“没有视频”。
- 未使用品牌：`brand.name=''` → `TIKTOK-IP-002` **pass**；`brand.name` 为 null/未接入 → **skipped**；使用品牌但授权状态/文件缺失 → **skipped**。
- 无宣称：`CLAIM-EFFICACY-002` / `ABSOLUTE-002` / `PROMO-003` 的 claim/price_claim 子条件不成立 → **pass**；有宣称但证据/价格数据缺失 → **skipped**，不得判虚假或夸大。
- 文本已命中：即使 OCR/视觉/图片数据缺失，也不得把已命中的文本违规降级为 skipped 或 pass；应按第 1 条先返回 hit。
- 必填型字段（成分、尺码表、原产国、必需认证）：缺失即 **hit**（由对应规则声明），但非必填/无触发条件时不得强制判 hit。

## 5. JSON 变更（t75）

- `schema_version`：`1.0.0` → `1.1.0`；`generated_at=last_verified=2026-12-14`。
- 顶层新增：`missing_data_policy`、`region_matrix`、`retired_rules`、`counts`、`data_requirements`；规则/补充检查新增 `requires_data`、`missing_data_semantics`、`missing_data_note`，部分规则/补充检查新增可选 `empty_data_semantics`。
- `regions_applicable` 更新：`CLAIM_EFFICACY-001`、`ABSOLUTE-001/002`、`PROMO-001/002/003`、`IP-001/002/003` 扩展到 ID/MY/PH/TH/VN；`IMAGE-001/003/004/005/006/007/008` 为五国；`TIKTOK-IMAGE-002` 移入 `retired_rules`（`superseded_by=TIKTOK-IMAGE-001`）。
- 视频规则 `TIKTOK-IMAGE-004` 主来源改挂 S18 通用指南（5MB句），`max_size_mb_by_region` 五国均 5MB；`message/suggestion` 写明冲突与 pending，不再写“MY 先按 20MB”。
- 新增来源 S18（TH 通用指南，2026-12-09）、S19（TH 标题页，2026-12-10）、S20（MY 通用指南，2026-03-16）、S21（PH 通用指南，日期未显示）；`sources[].effective_date` 对 S21 为 `null` 且 `date_status=not_displayed`。
- `counts`：`active_rules=27, retired_rules=1, supplemental_checks=3, pending_confirmations=8 (open=5, resolved=3), sources=21, data_requirements=44`。
- 两份规则 JSON 内容完全一致：`docs/平台规则/tiktok.rules.json` 与 `apps/api/app/data/platform_rules/tiktok.rules.json`。

## 6. 后端接入状态与剩余缺口（t118 更新）

1. **按地区过滤（已实现）**：`evaluate_platform_rules()` 先按 `regions_applicable` 判断，地区不适用规则记入 `rules_not_applicable`；GLOBAL 仍评估全量 advisory 规则。
2. **缺数据不伪造 pass（已实现）**：缺字段按 `missing_data_semantics` 进入 `rules_skipped`（附 `rules_skipped_details`）；单条 `evaluate_platform_rule()` 也返回 `skipped=True`。明确空值（如 `videos=[]`）走 `empty_data_semantics`；数据源缺失（`videos` 未提供）不得当作空值 pass。
3. **数据准入（已实现主要字段，仍有采集缺口）**：已读取 `requires_data`；`image.width/height` 由 ProductImage `width_px/height_px` 落库；视频可从 `Generation.content.videos` 或 `ProductImage.video_meta` 读取，但业务尚未写入视频元数据，缺失时进入 skipped/manual；OCR/视觉分析走自动证据与人工复核规则；价格/证书/品牌授权/店铺字段已落 Product 过渡列。独立 video/price/certifications/brand/store 表仍可后续迁移。
4. **ORIGIN-003（已实现）**：受管制品类校验 BPOM/SPP-IRT/PSAT/product_registration_number 等必需 token、证书有效期/状态与 required_by_category；普通三品类无宣称不误报，但出现 BPOM/HALAL 等认证宣称且无有效证据按 high。
5. **地区矩阵（仍为 pending 口径）**：`TIKTOK-IMAGE-004` 的 `max_size_mb_by_region` 已全部为 5（保守值），但这是 pending 冲突值；后端日志/UI 应标“口径待确认”，不要展示为平台最终答案。`S21` 的 `effective_date=null` 仅用于来源记录；规则的 `effective_date` 仍取原主来源日期，保证现有测试的日期非空约束不被破坏。
6. **补充检查**：`TIKTOK-TITLE-FORMAT-001/002`、`TIKTOK-DESC-FORMAT-001` 仍在 `supplemental_checks`，不参与 8 类评分；原有测试要求 `TIKTOK-TITLE-FORMAT-002` 的 source_url 指向 partner.tiktokshop.com，本轮未改动。
7. **confidence 取值**：规则只写 `official`/`interpreted`；补充检查按既有测试允许 `supplemental`。未确认事项只在 `pending_confirmations` 中出现，不能写 `confidence=pending`。

## 7. 仍可能 skipped 的规则（不得伪造 pass）

以下数据源缺失时，对应规则/子检查应输出 skipped（或在其 missing map 写明 hit）：

- 图片宽高未回填：`TIKTOK-IMAGE-001`、`TIKTOK-IMAGE-003`。
- 无视频数据源未接入：`TIKTOK-IMAGE-004`、`TIKTOK-IMAGE-007`（视频子项）；显式 `videos=[]` 时 IMAGE-004 pass。
- OCR/视觉分析未接入：`IMAGE-005/006/007/008`、`CLAIM-EFFICACY-001/003`、`ABSOLUTE-001/002`、`IP-001/003` 的图片/视频子项。
- 价格/历史价/活动记录缺失：`PROMO-002/003`（价格或比价宣称检查）；无价格宣称时 PROMO-003 可按 `empty_data_semantics` pass。
- 认证/资质/获奖/授权/检测报告缺失：`CLAIM-EFFICACY-002`、`ABSOLUTE-002`、`ORIGIN-003`、`IP-001/002`。
- 品牌授权状态/文件/店铺信息缺失：`IP-002/003`。
- SKU 尺码数据缺失：`IMAGE-008`（跨字段部分）、`SIZE-003`。

> 规则：**缺字段 = 无法判断 = skipped/人工复核，不是 pass**；只有 JSON 的 `empty_data_semantics` 明确写出 pass 的条件式场景（无视频、无品牌、无宣称等）才允许 pass。

## 8. 来源清单（21 条）

| 编号 | 地区 | Updated at / 生效日期 | 标题 | URL |
| --- | --- | --- | --- | --- |
| S01 | ID | 2026-12-10 | Product Titles, Descriptions, Images & Videos in Indonesia | https://seller-id.tokopedia.com/university/essay?knowledge_id=7065663894374161&lang=en |
| S02 | ID | 2026-12-10 | Product Listing Guidelines (Indonesia) | https://seller-id.tokopedia.com/university/essay?knowledge_id=10000849&lang=en |
| S03 | ID | 2026-11-09 | Mandatory Product Attributes (Indonesia) | https://seller-id.tokopedia.com/university/essay?knowledge_id=7753813385578241&lang=en |
| S04 | ID | 2026-03-19 | Pricing Guidelines (Indonesia) | https://seller-id.tokopedia.com/university/essay?knowledge_id=3430754362115856&lang=en |
| S05 | ID | 2026-09-29 | Size Chart Guidelines for Fashion Sellers (Indonesia) | https://seller-id.tokopedia.com/university/essay?knowledge_id=8092518479693569&lang=en |
| S06 | ID | 2025-06-12 | Misleading Product Listings (Indonesia) | https://seller-id.tokopedia.com/university/essay?knowledge_id=5897939013666561&lang=en |
| S07 | ID | 2025-06-12 | Exaggerated Product Descriptions (Indonesia) | https://seller-id.tokopedia.com/university/essay?knowledge_id=6835094312912642&lang=en |
| S08 | ID | 2026-09-24 | False Display of Information and AIGC Guidelines (Indonesia) | https://seller-id.tokopedia.com/university/essay?knowledge_id=4498177639040769&lang=en |
| S09 | MY | 2026-12-10 | Product Titles, Descriptions, Images & Videos in Malaysia | https://seller-my.tiktok.com/university/essay?knowledge_id=4138822087902977&lang=en |
| S10 | MY | 2026-08-27 | How to Add and Manage Products (Malaysia) | https://seller-my.tiktok.com/university/essay?knowledge_id=7753778887919361&lang=en |
| S11 | PH | 2026-12-10 | Product Titles, Descriptions, Images & Videos in the Philippines | https://seller-ph.tiktok.com/university/essay?identity=1&knowledge_id=1456326765184769&role=1 |
| S12 | VN | 2026-12-09 | Product Listing Guidelines (Vietnam) | https://seller-vn.tiktok.com/university/essay?knowledge_id=6837791128454914&lang=en |
| S13 | TH | 2022-11-09 | Product Listing Guidelines (Thailand) | https://seller-th.tiktok.com/university/essay?knowledge_id=10008548&lang=en |
| S14 | US | 2026-12-13 | Product Listing Policy (US) | https://seller-us.tiktok.com/university/essay?course_type=1&from=search&identity=1&knowledge_id=3196690250417921&role=1 |
| S15 | US | 2026-06-26 | Guidelines for Listing Apparel Products (US) | https://seller-us.tiktok.com/university/essay?knowledge_id=3055494219695885&lang=en |
| S16 | US | 2026-12-03 | TikTok Shop Intellectual Property Policy (US) | https://seller-us.tiktok.com/university/essay?knowledge_id=10013556&lang=en |
| S17 | GLOBAL | 2026-09-07 | TikTok Shop Partner Center — Diagnose and optimize product (title field) | https://partner.tiktokshop.com/docv2/page/diagnose-and-optimize-product-202411 |
| S18 | TH | 2026-12-09 | TikTok Shop Product Listing Guidelines (Thailand) | https://seller-th.tiktok.com/university/essay?knowledge_id=10009152&lang=en |
| S19 | TH | 2026-12-10 | Product Titles, Descriptions, Images & Videos (Thailand) | https://seller-th.tiktok.com/university/essay?knowledge_id=7066060516738833&lang=en |
| S20 | MY | 2026-03-16 | TikTok Shop Product Listing Guidelines (Malaysia) | https://seller-my.tiktok.com/university/essay?knowledge_id=10008559&lang=en |
| S21 | PH | 页面未显示 | TikTok Shop Product Listing Guidelines (Philippines) | https://seller-ph.tiktok.com/university/essay?knowledge_id=7654193087743745&lang=en |

> 抓取/核实日期：2026-12-14。S18–S21 为 t75 新增；S21（PH）页面未显示 Updated at，`effective_date=null`、`date_status=not_displayed`。S13 为 TH 2022 旧页，仅保留作历史来源，不再支撑 active rule 的现行口径。

## 9. 未解决项（pending_confirmations）

| 编号 | 状态 | 事项 | 说明 |
| --- | --- | --- | --- |
| PC-001 | resolved | 泰国站页面时效 | 已复核 TH 卖家中心新页面：Product Listing Guidelines（S18，2026-12-09）与 Product Titles（S19，2026-12-10）取代 2022 年旧页；图片 600×600、主图纯色白推荐、占比≥60%、彩色、视频（指南 5MB / 标题页 100MB 冲突）均以新页为准。旧页不再作为现行规则来源。 |
| PC-002 | pending | 马来西亚视频大小冲突 | MY 出现三份官方口径：Product Listing Guidelines S20（2026-03-16）视频≤5MB；Product Titles S09（2026-12-10）≤100MB；How to Add and Manage Products S10（2026-08-27）≤20MB。TIKTOK-IMAGE-004 暂取最保守 5MB（warn），仍需卖家中心/客服确认。 |
| PC-003 | resolved | TH 图片 60% 占比与彩色要求 | 已通过 S18（2026-12-09）核实 TH：商品占画面≥60%、彩色、主图纯色（白色推荐）；TIKTOK-IMAGE-005 的 TH 特例已与五国统一。 |
| PC-004 | resolved | MY/PH 的 claim/absolute/promo 与 IP 逐条政策未抓取 | 已抓取 MY S20 与 PH S21 通用商品指南，两者与 ID/TH/VN 通用指南同模板，覆盖 claim/absolute/promo/IP 与图片、标题、品牌授权。MY/PH 已放入相关规则 regions_applicable；PH 页面日期未知另列 PC-008。 |
| PC-005 | pending | SEA 各国产地/尺码/认证法规差异 | ORIGIN 规则（TIKTOK-ORIGIN-001/002/003）与 SIZE_CHART 规则目前只基于 US Product Listing Policy、ID Mandatory Attributes、ID Size Chart Guidelines；MY/PH/TH/VN 的本地原产地、尺码表、认证要求未逐国核对，不能直接视为 SEA 通用。本轮新增的通用指南未覆盖这些品类法规细节。 |
| PC-006 | pending | US 规则是否适用于 SEA | US Apparel Guidelines 与 US Product Listing Policy 的详细规则（分层成分、原产国、材质宣称举例、纯白主图、视频 5MB 等）未在 SEA 页面逐字确认；除明确列为 additional_sources 外，不把 US-only 规则扩展到 SEA。 |
| PC-007 | pending | 五国视频大小通用指南与标题页冲突 | ID/MY/PH/TH 的商品标题页（S01/S09/S11/S19）写视频最大 100MB；五国通用指南（S02/S12/S18/S20/S21）均写最大 5MB；MY Add & Manage（S10）另写 20MB；VN 目前只看到 5MB。TIKTOK-IMAGE-004 统一采用保守值 5MB（warn），未确认哪个是当前上架后台的实际上限。 |
| PC-008 | pending | PH 通用指南页面生效日期未显示 | PH TikTok Shop Product Listing Guidelines（S21，knowledge_id=7654193087743745）正文为官方规则，但页面未显示 Updated at/生效日期；MY S20 显示 2026-03-16，其余四国通用指南显示 2026-12-09/10。涉及 PH 新扩展的 claim/absolute/promo/IP 规则生效日期待向卖家中心确认，暂不把 PH 单一日期写成 official effective_date。 |

## 10. 验收自检

- [x] 区域矩阵覆盖 ID/TH/MY/VN/PH（US 参照），逐条规则已更新 `regions_applicable`，并保留 `source_url`、`effective_date`、`last_verified`、`region`、`confidence`。
- [x] t69 的 6 项待确认逐项处理：3 项 resolved、3 项保留 pending；新增 PC-007/PC-008，未把未确认项标 official。
- [x] 定义 `requires_data` / `missing_data_semantics` / `empty_data_semantics`，明确缺字段 skipped/pass 语义、字段落点与来源；当前模型未有的字段列入新表/加列建议。
- [x] JSON 采用 27 active + 1 retired + 3 supplemental，含 44 data_requirements、21 sources；两份规则文件同步。
- [x] t118 已更新平台规则实现、测试、规则 JSON counts 与本契约/规则表；历史 t75 仅改 `docs/平台规则/` 与规则副本的记录保留在对应交付说明中。
