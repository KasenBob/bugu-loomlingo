# TikTok Shop 官方规则表（东南亚优先）

- 平台：TikTok Shop（仅此平台）
- 范围：印度尼西亚（ID）、泰国（TH）、马来西亚（MY）、越南（VN）、菲律宾（PH）；辅以美国站（US）官方页面作参照
- 生成日期：2026-12-14　｜　最近核实：2026-12-14（t69 初版；t75 地区矩阵与数据源契约更新：2026-12-14）
- 机器可读版本：[tiktok.rules.json](./tiktok.rules.json)（27 条生效主规则 + 1 条退役规则 + 3 条未入 8 类的补充检查；schema 1.4.0）
- 地区与数据源契约：[TikTok-Shop-地区与数据源契约.md](./TikTok-Shop-地区与数据源契约.md)
- 调研报告：[TikTok-Shop-调研报告.md](./TikTok-Shop-调研报告.md)

> 重要边界：所有规则均来自已抓取的 TikTok Shop 卖家中心官方政策页，未凭空编造。官方页面有地区/时效差异；未逐站核实的要求写在“待确认”里，**不当作 official**。`region` 是主范围标签，后端请以 `regions_applicable` 为准。

## 1. 规则字段说明（与 JSON 一一对应）

每条规则包含：

| 字段 | 含义 |
| --- | --- |
| `rule_id` | 规则编号，如 `TIKTOK-TITLE-001` 风格的 `TIKTOK-<CATEGORY>-<序号>`；本表按 8 类使用 `TIKTOK-COMPOSITION-001` 等 |
| `platform` | 固定 `tiktok` |
| `category` | 映射现有 8 类：`COMPOSITION` / `SIZE_CHART` / `ORIGIN` / `IMAGE` / `CLAIM_EFFICACY` / `ABSOLUTE` / `PROMO` / `IP` |
| `condition` | 可执行判断：`type`（判断器）+ 字段/正则/长度/阈值/地区子表；见各规则 |
| `level` | `warn` / `high` |
| `message` | 中文命中提示（“哪里违规”） |
| `suggestion` | 中文修改建议（“怎么改”） |
| `source_url` | 官方来源 URL（必填） |
| `source_title` | 来源页面标题 |
| `source_quote` | 来源原文摘录，便于复核 |
| `effective_date` | 来源页面显示的更新/生效日期（`Updated at`，格式 YYYY-MM-DD） |
| `last_verified` | 本次核实日期 `2026-12-14` |
| `region` | 主范围标签：`ID` / `MY` / `PH` / `TH` / `VN` / `SEA` / `US` / `GLOBAL` |
| `regions_applicable` | 实际核实适用的市场集合（后端过滤使用；本轮五国均逐条确认） |
| `region_notes` | 地区差异说明 |
| `confidence` | `official`（要求/口径直接来自官方）、`interpreted`（官方要求明确，但正则/阈值/格式或跨站归纳为工程化补充，需复核）或 `supplemental`（补充检查） |
| `requires_data` | 该规则依赖的数据字段清单（`data_id`），缺字段时跳过，不伪造 pass |
| `missing_data_semantics` | 缺字段时每个 `data_id` 的语义：`skipped`（数据缺失，规则不评估）或 `pass`（仅在规则明确声明时）；“明确无视频”走 `empty_data_semantics`（`videos=[]`），数据源未采集仍是 skipped |
| `empty_data_semantics` | （可选，条件式规则填写）字段明确为空时语义：`skipped` / `pass` / `hit` / `pending`，逐字段列出；未填写按 `missing_data_policy` 处理 |

> 规则数据依赖、缺失/空值语义与字段落点见[地区与数据源契约](./TikTok-Shop-地区与数据源契约.md)。
>
> 字段映射到本应用：`title`→`content.title`，`description`→`content.description`，`bullets`→`content.bullets`，`fabric`→`content.fabric`，`care`→`content.care`；`images`/`videos`→`ProductImage` 及其宽高/kind/OCR 文本；`attributes.*`、`size_chart`、`certifications`、`price` 为商品/上架属性的逻辑字段，接入时按后台字段映射。当前 `apps/api/app/services/compliance.py` 的 8 个检查类名即本表 `category`。

### 条件（condition）判断器类型约定

| type | 用途 | 关键参数 |
| --- | --- | --- |
| `regex` | 文案/OCR 文本模式匹配 | `field`、`pattern`、`flags`、可选 `exclude_pattern` |
| `length` / `word_count` | 长度/词数 | `field`、`min`/`max` |
| `required_field` | 必填字段 | `field`、`require_units` 等 |
| `composition_format` | 成分格式 | 纤维词表、百分比合计区间、多层关键词 |
| `material_claim_consistency` | 材质宣称对照 | `claim_pattern`、`spec_fields` |
| `composition_layers` | 多层成分标注 | 分层关键词 |
| `required_measurements` | 品类必填测量项 | `by_product_type`、`measurement_aliases` |
| `size_chart_coverage` | 尺码表覆盖/映射 | `sku_field`、禁用模糊词 |
| `attribute_equals` / `attribute_consistency` | 属性等值/一致性 | `expected`、`compare_with` |
| `required_certifications` | 类目证书 | `required_by_category`、`claim_pattern` |
| `image_dimension` / `image_count` / `video_limits` | 图片/视频技术规格 | 最小宽高、最大数量、按地区上限 |
| `image_visual_rules` / `image_content_rules` | 图片视觉/内容检查 | 背景、占比、遮挡、真实性和地区子表 |
| `cross_field_consistency` | 跨字段一致性 | `pairs`、`forbid_contradiction` |
| `claim_requires_evidence` / `unverifiable_credential_claim` | 宣称需证据 | `claim_pattern`、可接受的证据字段 |
| `price_rules` | 价格规则 | 含税、划线价 > 促销价、异常行为 |
| `ip_infringement` / `brand_authorization` | 知识产权/品牌授权 | 禁用词、授权来源、授权文档 |

## 2. 8 类映射概览

| category | 规则数 | 主要检查字段 | 说明 |
| --- | --- | --- | --- |
| COMPOSITION | 3 | fabric、title/description | 纤维名+百分比、材质宣称一致性、多层成分 |
| SIZE_CHART | 3 | size_chart、skus.sizes | 合身服装尺码表、品类必填测量项、SKU 覆盖与映射 |
| ORIGIN | 3 | origin_country、attributes.imported_goods、certifications | 原产国真实、印尼 Imported Goods 字段、受管制品类认证 |
| IMAGE | 7 条生效 + 1 条退役 | images、videos、title/description 一致性 | 尺寸、数量/主图、视频、背景/占比/画质、遮挡、真实性、跨字段一致 |
| CLAIM_EFFICACY | 3 | title/description/bullets/OCR | 医疗/减肥/抗菌功效、无证据性能宣称、即时/保证效果 |
| ABSOLUTE | 2 | title/description/bullets/OCR | No.1/最佳/第一/唯一/100% 天然、虚假奖项认证 |
| PROMO | 3 | title、price | 标题促销信息、价格透明/划线价、促销价与比价真实可证 |
| IP | 3 | 全字段 | 假货/侵权、品牌授权、站外联系方式/链接/他平台引用 |

## 3. 规则明细（27 条生效 + 1 条退役）

> 来源列 `[S01]` 对应第 6 节来源清单；完整 `source_title`、`source_quote`、`effective_date`、`condition` 字段见 JSON。日期均为来源页面显示的 `Updated at`。

### 3.1 COMPOSITION（成分）— 3 条

| rule_id | level | 区域/置信度 | 可执行条件 | message / suggestion | 来源/日期 |
| --- | --- | --- | --- | --- | --- |
| TIKTOK-COMPOSITION-001 | high | 五国（ID/MY/PH/TH/VN）/interpreted | `composition_format`：`fabric` 必须含纤维词表之一 + 百分比；各层百分比合计 95–105；出现 shell/lining/filling/面料等关键词时按层校验 | 成分需写明纤维名称+百分比，合计约 100% / 按“面料/里料/填充”填纤维通用名与百分比，如 95% cotton, 5% spandex | [S01] 2026-12-10；[S15][S09][S12] |
| TIKTOK-COMPOSITION-002 | high | ID/interpreted | `material_claim_consistency`：title/description/fabric 命中 100% pure cotton/纯棉/羊绒/真皮等宣称时，与 fabric、attributes.material 对照，矛盾即命中 | 材质宣称与真实成分不一致 / 以检测报告/成分单修正，删除或改“100% 纯棉、羊绒、真皮”等高档材质表述 | [S06] 2025-06-12；[S15] |
| TIKTOK-COMPOSITION-003 | warn | US/official | `composition_layers`：多材质时需 primary+secondary 或 shell/面料、lining/里料、filling/填充 标签 | 多材质未按主/次或分层标注 / 按“面料：95% 棉、5% 氨纶；里料：100% 涤纶”标注 | [S15] 2026-06-26 |

### 3.2 SIZE_CHART（尺码）— 3 条

| rule_id | level | 区域/置信度 | 可执行条件 | message / suggestion | 来源/日期 |
| --- | --- | --- | --- | --- | --- |
| TIKTOK-SIZE-001 | high | ID/official | `required_field`：`size_chart` 非空；数值带 `cm/in/inch/kg/lb/litres` 等单位；非合身关键配饰的豁免条件单独处理 | 合身穿戴类服装缺少清晰尺码表或单位 / 填写每码测量值与单位，如 M：腰围 68 cm、臀围 92 cm | [S05] 2026-09-29 |
| TIKTOK-SIZE-002 | high | ID/official | `required_measurements`：按品类校验；lingerie bottoms 至少 waist 和/或 hip；有杯码文胸 underbust/band+cup_size，无杯码 bust+underbust；pants waist/hip/rise/inseam；shorts waist/hip+一项裤长 | 缺少品类必填测量项 / 按品类补全并标注单位（别名表见 JSON） | [S05] 2026-09-29 |
| TIKTOK-SIZE-003 | high | ID/official | `size_chart_coverage`：所有可选 SKU 都在尺码表或有明确字母/数字映射；禁 standard size/regular length/fits most/one size fits all/均码通用；禁无关通用模板；Free Size 须解释对应尺码 | 尺码表未覆盖 SKU 或使用模糊词/模板 / 覆盖每个可选尺码，补充数字码↔字母码映射，删除模糊描述 | [S05] 2026-09-29 |

### 3.3 ORIGIN（原产地/合规属性）— 3 条

| rule_id | level | 区域/置信度 | 可执行条件 | message / suggestion | 来源/日期 |
| --- | --- | --- | --- | --- | --- |
| TIKTOK-ORIGIN-001 | high | US/official | `attribute_consistency`：`origin_country` 非空，与 `attributes.country_of_origin`、description 对照，禁止误导性产地（如多国零件却标 Made in USA） | 原产国缺失/矛盾/误导 / 如实填写“Made in ... / Country of origin: ...”，多国生产时说明组装地、部件来源和包装地 | [S14] 2026-12-13 |
| TIKTOK-ORIGIN-002 | high | ID/official | `attribute_equals`：`attributes.imported_goods` ∈ {Yes, No}；海外原产→Yes，印尼本地→No，并和原产国一致 | 印尼站 Imported Goods 缺失或与原产地不一致 / 海外原产选 Yes，本地采购选 No，并与原产国字段核对 | [S03] 2026-11-09 |
| TIKTOK-ORIGIN-003 | high | ID/interpreted | `required_certifications`：食品饮料需 BPOM/SPP-IRT/PSAT/注册号之一；健康补充剂、化妆品需 BPOM；文案宣称 BPOM/PIRT/HALAL 等须有有效证明 | 受管制品类缺证书，或宣称认证但无证明 / 按类目上传有效证书/注册号；未取得前不做认证宣称 | [S03] 2026-11-09 |

### 3.4 IMAGE（图片/视频）— 7 条生效 + 1 条退役

| rule_id | level | 区域/置信度 | 可执行条件 | message / suggestion | 来源/日期 |
| --- | --- | --- | --- | --- | --- |
| TIKTOK-IMAGE-001 | high | 五国（ID/MY/PH/TH/VN）/official | `image_dimension`：所有图片 ≥600×600 | 图片低于 600×600 / 导出为至少 600×600 后重新上传 | [S01] 2026-12-10；[S09][S11][S12][S02][S18][S19][S20][S21] |
| TIKTOK-IMAGE-003 | warn | 五国（ID/MY/PH/TH/VN）/official | `image_count`：图片 ≤9、方形（容差 0.02）、必须有 1 张主图（第 1 张），主图正面完整展示、不裁切 | 图片超 9 张/非方形/缺主图/主图未展示正面全貌 / 最多 9 张方图，选 1 张正面完整主图，其余展示侧面、背面、细节 | [S01] 2026-12-10；[S12][S02][S18][S19][S20][S21] |
| TIKTOK-IMAGE-004 | warn | 五国（ID/MY/PH/TH/VN）/interpreted | `video_limits`：视频 ≤1；五国统一保守上限 5MB/视频（通用指南 S02/S12/S18/S20/S21）；标题页 ID/MY/PH/TH 写 100MB、MY Add & Manage 写 20MB，冲突见 PC-002/PC-007 | 视频超过 1 个或大于 5MB（保守上限） / 每商品最多 1 个视频；平台确认最终上限前按 5MB 控制，以实际上传提示/客服为准 | [S18] 2026-12-09；[S09][S10][S12][S02][S11][S19][S20][S21] |
| TIKTOK-IMAGE-005 | high | 五国（ID/MY/PH/TH/VN）/interpreted | `image_visual_rules`：五国统一：主图纯色背景（白色推荐）、商品占比 ≥60%、彩色、主图正面完整不裁切；每图不同角度、高清 | 主图背景/占比/颜色/角度不合规 / 纯色背景（白推荐），商品正面完整占画面≥60%，彩色高清，多角度不重复 | [S01] 2026-12-10；[S12][S02][S09][S11][S18][S19][S20][S21] |
| TIKTOK-IMAGE-006 | high | 五国（ID/MY/PH/TH/VN）/official | `image_content_rules`：五国统一禁模糊/像素化、贴纸/水印/文字等遮挡商品；旧 TH 专属“文字叠加”项已退役 | 图片模糊/像素化或被贴纸水印遮挡 / 使用高清原图，删除贴纸、水印、文字遮挡物，确保商品清晰可见 | [S01] 2026-12-10；[S12][S02][S18][S19][S20][S21] |
| TIKTOK-IMAGE-007 | high | 五国（ID/MY/PH/TH/VN）/official | `image_content_rules`：图片/视频真实反映所售商品；禁不包含的配件、未交付物品、虚假前后对比、夸大效果、遗漏关键信息 | 图片/视频与实收商品不一致或虚假对比 / 只展示客户实际收到的商品和配件，删除前后对比与夸大效果图 | [S01] 2026-12-10；[S06][S02][S12][S18][S19][S20][S21] |
| TIKTOK-IMAGE-008 | high | 五国（ID/MY/PH/TH/VN）/official | `cross_field_consistency`：title/description/images/attributes/skus 成对对照（颜色、尺码、材质、数量、包装内容等），禁止矛盾 | 标题/描述/图片/规格不一致 / 逐项核对并同步为同一真实事实 | [S01] 2026-12-10；[S02][S12][S18][S19][S20][S21] |

> **已退役**：`TIKTOK-IMAGE-002`（TH 800×800，S13/2022-11-09）已移入 JSON 的 `retired_rules`，不再参与现行规则评估；TH 现适用 `TIKTOK-IMAGE-001`（≥600×600，S18/S19）。

### 3.5 CLAIM_EFFICACY（功效宣称）— 3 条

| rule_id | level | 区域/置信度 | 可执行条件 | message / suggestion | 来源/日期 |
| --- | --- | --- | --- | --- | --- |
| TIKTOK-CLAIM-EFFICACY-001 | high | 五国（ID/MY/PH/TH/VN）/official | `regex`：title/description/bullets/OCR 命中 cure/treat/prevent + 疾病、weight loss/fat burning/lose N kg、antibacterial/medical grade、治疗/治愈/减肥/燃脂/抗菌/矫正驼背 等 | 出现医疗/减肥/抗菌/塑形矫正功效 / 只描述面料、版型、舒适度等可验证属性，删除医疗健康功效 | [S18] 2026-12-09；[S12][S15][S02][S20][S21][S06] |
| TIKTOK-CLAIM-EFFICACY-002 | high | ID/official | `claim_requires_evidence`：命中 100% natural/organic/original/纯天然/临床验证/科学验证/医生推荐/保证效果 等，且无 certifications/test_reports/qualifications 支持 | 无证据的性能/功效或 100% 天然/有机宣称 / 删除无证据宣称；有证据时上传并准确引用 | [S07] 2025-06-12 |
| TIKTOK-CLAIM-EFFICACY-003 | high | ID/official | `regex`：instant/immediately/overnight/within N days + result/effect/slim/skin 等、guaranteed results、miracle、before & after、立即/瞬间/天内见效/保证效果/奇迹/前后对比；`exclude_pattern` 排除物流时效语境 | 承诺即时/保证效果、奇迹或前后对比 / 删除时效性和保证性效果表述；物流时效需人工复核不判违规 | [S06] 2025-06-12 |

### 3.6 ABSOLUTE（绝对化用语）— 2 条

| rule_id | level | 区域/置信度 | 可执行条件 | message / suggestion | 来源/日期 |
| --- | --- | --- | --- | --- | --- |
| TIKTOK-ABSOLUTE-001 | high | 五国（ID/MY/PH/TH/VN）/official | `regex`：No.1/no 1/number one/top 1/#1、the best/first/only/most…、best seller、100% natural/organic/pure/original、全网第一/销量第一/顶级/唯一/绝对/最好/100% 天然 等 | 使用绝对化/最高级表述 / 改为成分、版型、尺码、适用场景等可验证事实 | [S18] 2026-12-09；[S07][S12][S02][S20][S21][S06] |
| TIKTOK-ABSOLUTE-002 | high | 五国（ID/MY/PH/TH/VN）/official | `unverifiable_credential_claim`：获奖/award winner/officially endorsed/certified by/partnered with、FDA/GMP/ISO/BPOM 等或“获奖/官方认证/代言/推荐品牌”，且无 certifications/qualifications/authorization_documents | 虚假获奖/认证/品牌关联宣称 / 删除无证明表述；有证明则上传并保证图文与证明一致 | [S18] 2026-12-09；[S06][S02][S12][S20][S21][S07] |

### 3.7 PROMO（促销与价格）— 3 条

| rule_id | level | 区域/置信度 | 可执行条件 | message / suggestion | 来源/日期 |
| --- | --- | --- | --- | --- | --- |
| TIKTOK-PROMO-001 | high | 五国（ID/MY/PH/TH/VN）/official | `regex`（仅 title）：x% off、sale/discount/free shipping/limited time/last chance/best price/flash sale/buy now、限时/折扣/包邮/秒杀/特价/清仓/买一送一 等 | 标题含促销营销信息 / 删除促销词，只保留品牌（如有授权）、商品类型、材质/主成分、关键特征、数量/规格；促销信息放进允许的活动字段或真实可证的价格展示 | [S18] 2026-12-09；[S09][S11][S01][S02][S12][S19][S20][S21] |
| TIKTOK-PROMO-002 | high | 五国（ID/MY/PH/TH/VN）/official | `price_rules`：含税总价；`list_price > sale_price`；禁异常高低价、短时间大幅波动、异常高运费、低价引流不履约 | 价格不完整/划线价不高于促销价/异常定价 / 显示含税总价，区分划线价与促销价，保持 list price > sale price，不做异常价格和运费 | [S04] 2026-03-19；[S02][S12][S18][S20][S21] |
| TIKTOK-PROMO-003 | high | 五国（ID/MY/PH/TH/VN）/interpreted | `regex`：lowest price/cheapest/best price/price match/guaranteed lowest/up to N% off/save up to N%/compare at/elsewhere、全网最低/最低价/史上最低/保价/原价…现价；`require_verifiable_reference` 核对 list_price/历史价/活动记录 | 最低价/保价/比价/夸大折扣无依据 / 删除无法证明的低价与比价宣称；折扣与原价、活动记录一致，不虚构划线价 | [S18] 2026-12-09；[S04][S02][S12][S20][S21] |

### 3.8 IP（知识产权）— 3 条

| rule_id | level | 区域/置信度 | 可执行条件 | message / suggestion | 来源/日期 |
| --- | --- | --- | --- | --- | --- |
| TIKTOK-IP-001 | high | 五国（ID/MY/PH/TH/VN）/interpreted | `ip_infringement`：全字段；禁用 counterfeit/knockoff/replica/dupe/fake/1:1/高仿/仿品/假货/原单/复刻；品牌名/logo、版权图、设计专利、名人姓名/肖像需授权 | 疑似假货/仿品或未授权使用他人商标、版权、肖像 / 下架假货仿品，只售正品或已授权商品；用品牌、图片、名人肖像/设计前取得授权并提交证明 | [S02] 2026-12-10；[S16][S12][S18][S20][S21] |
| TIKTOK-IP-002 | high | 五国（ID/MY/PH/TH/VN）/official | `brand_authorization`：使用品牌名/logo、店铺名/头像前需 Qualification Center 品牌授权；未授权时 title/description/images/seller_name/avatar 均禁用 | 使用品牌名/logo 但无有效品牌授权 / 只在获授权后销售并在资质中心完成 Brand Authorization；否则删除品牌名与 logo | [S18] 2026-12-09；[S16][S02][S09][S11][S12][S19][S20][S21][S14] |
| TIKTOK-IP-003 | high | 五国（ID/MY/PH/TH/VN）/official | `regex`：URL/www、邮箱、Shopee/Lazada/Amazon/Tokopedia/TikTok、WhatsApp/Telegram/WeChat/Line、t.me/wa.me、加微/微信号/扫码/二维码/站外下单/店铺名/卖家名；禁 QR 与站外引导，核对卖家名 | 标题/描述含站外联系方式、链接、二维码、卖家名或他平台引用 / 删除所有站外联系与引流，交易留在 TikTok Shop 站内 | [S01] 2026-12-10；[S14][S02][S09][S11][S12][S18][S19][S20][S21] |

## 4. 地区差异速查（t75 五国逐条确认）

| 项目 | ID | TH | MY | VN | PH | US（参照） |
| --- | --- | --- | --- | --- | --- | --- |
| 通用商品指南来源/日期 | S02，2026-12-10 | S18，2026-12-09 | S20，2026-03-16 | S12，2026-12-09 | S21，页面未显示 Updated at（PC-008） | S14，2026-12-13 |
| 商品标题页来源/日期 | S01，2026-12-10 | S19，2026-12-10 | S09，2026-12-10 | 未逐字核对 | S11，2026-12-10 | 不适用/见 S14 |
| 图片最小尺寸 | 600×600（S01/S02） | 600×600（S18/S19；2022 旧页 800 已退役） | 600×600（S09/S20） | 600×600（S12） | 600×600（S11/S21） | 600×600（S14） |
| 主图背景 | 纯色，白推荐 | 纯色，白推荐（S18/S19） | 纯色，白推荐 | 纯色，白推荐 | 纯色，白推荐 | 纯白（S14，参照） |
| 主图商品占比/彩色 | ≥60%，彩色 | ≥60%，彩色（S18 4.5） | ≥60%，彩色 | ≥60%，彩色 | ≥60%，彩色 | ≥60%，彩色（S14） |
| 图片数量/方形 | ≤9，方形，1 张主图 | 同左 | 同左 | 同左 | 同左 | 同左 |
| 视频数量/大小 | ≤1 / 标题页 100MB；通用指南 5MB（PC-007） | ≤1 / 标题页 100MB；通用指南 5MB（PC-007） | ≤1 / 标题页 100MB；通用指南 5MB；Add & Manage 20MB（PC-002/PC-007） | ≤1 / 通用指南 5MB | ≤1 / 标题页 100MB；通用指南 5MB（PC-007） | ≤1 / 5MB（S14） |
| 标题/描述 | 标题禁促销/站外信息；描述 ≥30 词（interpreted） | 同左（S18/S19） | 标题 ≥25 字符（S10）、禁促销；描述 ≥30 词 | 同通用指南 4.1/4.5 | 同通用指南 4.1/4.5 | 见 US Listing/Apparel |
| 功效/绝对化/促销/知识产权 | 早期专门页 S06/S07/S08 + 通用指南 | 通用指南 S18（2026-12-09）+ 标题页 S19 | 通用指南 S20（2026-03-16） | 通用指南 S12（2026-12-09） | 通用指南 S21（日期未显示，PC-008） | US Apparel/Listing/IP S14/S15/S16（参照） |
| 价格 | S04 Pricing（2026-03-19） | 通用指南含促销价/划线价要求 | 通用指南 3.1.4/3.1.5（价格） | 通用指南含促销价要求 | 通用指南含促销价要求 | 见 US S14 |
| 尺码表/原产地/认证 | ID 尺码 S05、属性 S03 完整 | 本地法规未逐国核对（PC-005） | 未逐国核对（PC-005） | 未逐国核对（PC-005） | 未逐国核对（PC-005） | US 原产国 S14；尺码/材质参照 S15 |

> **结论**：五国通用商品指南（S02/S12/S18/S20/S21）共同要求 600×600、主图纯色（白推荐）、占比 ≥60%、彩色、最多 9 张、最多 1 个视频、标题禁促销/站外信息、品牌授权、3.1.2 绝对化/3.1.4 夸大促销价/3.1.5 虚假认证/3.8 侵权/3.9 站外下单。视频大小在官方页面之间冲突（5MB / 20MB / 100MB），统一取保守 5MB 并保留 `warn`（PC-002/PC-007）。TH 旧页 S13（2022）被 S18/S19 取代；TH 800 规则退役。PH S21 无日期（PC-008）。

## 5. 待确认事项（t69 六项的处理结果 + 新增）

**已解决（保留历史记录）：**
- **PC-001（已解决）TH 页面时效**：2022 旧页 S13 已被 TH 通用指南 S18（2026-12-09）与 TH 标题页 S19（2026-12-10）取代；现行图片 600×600、占比 60%、彩色；旧 800×800 规则 `TIKTOK-IMAGE-002` 移入 `retired_rules`。
- **PC-003（已解决）TH 图片 60% 与彩色**：S18 4.5 明确“商品占画面至少 60%”“Images must be in colour”，主图背景为纯色（白推荐）。
- **PC-004（已解决）MY/PH 专门政策**：MY S20（2026-03-16）与 PH S21 通用指南均含 3.1.2 绝对化、3.1.4 夸大促销价、3.1.5 虚假认证/获奖、3.8 侵权、3.9 站外下单、4.1 标题、4.4 品牌授权、4.5 图片/视频；相关规则已扩展 `regions_applicable` 到 MY/PH。

**仍待确认（`confidence=pending`，不得写成 official）：**
1. **PC-002 MY 视频大小冲突**：MY S20 通用指南 5MB（2026-03-16）、S09 标题页 100MB（2026-12-10）、S10 Add & Manage 20MB（2026-08-27）；`TIKTOK-IMAGE-004` 暂取最保守 5MB（warn）。
2. **PC-005 SEA 各国产地/尺码/认证法规差异**：ORIGIN/SIZE_CHART 仍主要来自 US S14/S15、ID S03/S05；MY/PH/TH/VN 本地法规未逐国核对。
3. **PC-006 US 规则是否适用于 SEA**：US Apparel/Listing 的分层成分、原产国、材质宣称举例、纯白主图等未在 SEA 页面逐字确认；除 `additional_sources` 标注外不扩展。
4. **PC-007 五国视频大小通用指南与标题页冲突**：ID/MY/PH/TH 标题页 S01/S09/S11/S19 写 100MB；五国通用指南 S02/S12/S18/S20/S21 写 5MB；MY S10 写 20MB；VN 只见 5MB。`TIKTOK-IMAGE-004` 统一保守 5MB（warn），未确认后台上传的真正上限。
5. **PC-008 PH 通用指南页面生效日期未显示**：S21（knowledge_id=7654193087743745）为官方规则，但页面未显示 Updated at；涉及 PH 新扩展的 claim/absolute/promo/IP 规则生效日期待向卖家中心确认。

## 6. 未纳入 8 类的补充检查（3 条，不参与 8 类评分，建议单列）

| check_id | 要求 | 地区/置信度 | 来源/日期 |
| --- | --- | --- | --- |
| TIKTOK-TITLE-FORMAT-001 | 标题最少 25 个字符（`condition.type=length`） | MY / official | [S10]，2026-08-27 |
| TIKTOK-TITLE-FORMAT-002 | 商品标题 ≤255 字符（`condition.type=length`；Partner Center 标题字段诊断页） | 多站点（含 ID/MY/PH/TH/VN，及其他站点）/ official | [S17]，2026-09-07 |
| TIKTOK-DESC-FORMAT-001 | 描述至少 30 个词（`condition.type=word_count`） | SEA（ID/MY/PH/TH/VN）/interpreted | [S01] 2026-12-10；[S14] 2026-12-13 |

其他观察到但未写成独立规则的要求：标题避免特殊符号/特殊字符、全大写替代字母（S01、S14）；MY 标题与描述以马来语或英语为主、中文字符仅可作辅助（S09）；TH/VN 商品信息应使用当地官方语言（S13、S12）。这些属于平台格式/语言要求，不是本 8 类的内容合规判断，建议后续单列为“上架格式检查”。补充检查的 `requires_data`/缺失语义同样写在 JSON 中。

## 7. 来源清单

| 编号 | 地区 | 更新日期（页面 Updated at） | 页面标题 | URL |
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
| S21 | PH | 未显示（date_status=not_displayed） | TikTok Shop Product Listing Guidelines (Philippines) | https://seller-ph.tiktok.com/university/essay?knowledge_id=7654193087743745&lang=en |

> 抓取说明：以上页面于 2026-12-14 通过公开可访问的卖家中心政策页抓取，日期取自页面正文的 `Updated at`；US Product Listing Policy 与相关页面的 URL 以实际抓取 URL 为准。S08（AIGC Guidelines）已列入来源清单，当前规则表主要将其作为背景参考，未单独生成规则。S13 为 TH 2022 旧页，仅保留为历史来源并在 `retired_rules` 中说明，不再作为现行规则依据。

## 8. 给后端/规则引擎的接入建议

1. 先按 `regions_applicable` 过滤（例如商品站点为 TH 时只取包含 `TH` 的规则），不要只看 `region` 标签。
2. `condition.type` 按第 1 节约定实现判断器；先实现高价值、低误报的 `regex`、`length`、`word_count`、`image_dimension`、`image_count`、`video_limits`、`composition_format`，再逐步增加视觉/跨字段规则。
3. 将 `level` 映射到现有评分：`warn` 扣 6 分、`high` 扣 15 分（与 `apps/api/app/services/compliance.py` 的现有 `PENALTY` 一致）；本表不新增超出 warn/high 的等级。
4. `confidence=interpreted` 的规则建议在 UI/日志中标记“规则口径需复核”，不要直接对外宣称“TikTok 官方规定”；`pending_confirmations` 中的条目在解决前不要升级为 official。
5. 机器规则不替代人工审核：材质宣称、品牌授权、证书、AIGC 图片真实性等需要证据/人工核验的判断应以 `require_evidence`/`require_authorization` 字段输出“待人工确认”，不要直接判定违规。
6. 数据缺失/空值语义：先按 `requires_data` 列出依赖字段，再按 `missing_data_semantics`/`empty_data_semantics` 处理；缺字段一律 `skipped`，不得伪造 `pass`。当前后端 `platform_rules.py`（t118）已按 `regions_applicable` 过滤并读取 `requires_data`/`missing_data_semantics`：缺数据进入 `rules_skipped`/`rules_skipped_details`，单条重查返回 `skipped=True`；`videos=[]` 明确无视频按 `empty_data_semantics` pass，视频数据源缺失仍 skipped/manual；ORIGIN-003 已实现证书有效性、必需 token 与认证宣称证据校验。
7. 完整字段落点与 skipped 契约见[地区与数据源契约](./TikTok-Shop-地区与数据源契约.md)。

## 9. 自检

- 规则数：27 条生效（COMPOSITION 3、SIZE_CHART 3、ORIGIN 3、IMAGE 7、CLAIM_EFFICACY 3、ABSOLUTE 2、PROMO 3、IP 3）+ 1 条退役（TIKTOK-IMAGE-002）；另有 3 条补充检查（TITLE-FORMAT-001/002、DESC-FORMAT-001）。
- 每条规则均有 rule_id、platform=tiktok、category（8 类之一）、condition、level（warn/high）、message、suggestion、source_url、source_title、effective_date、last_verified、region、confidence；`tiktok.rules.json` 已通过 `json.load` 校验，正则表达式均可编译，所有规则 URL 均在来源清单中。
- 无法确认的地区/时效差异全部列入第 5 节与 JSON `pending_confirmations`，未标 official；`requires_data`、`missing_data_semantics` 已逐规则写入 JSON，`empty_data_semantics` 由条件式规则按需填写。
- 收集到 44 个 `data_requirements` 字段（Product/ProductImage/Generation.content/新表/未落点分类），`counts.data_requirements=44`，详见地区与数据源契约。
- 已通过 `python3 -m json.tool`、规则字段/数据引用校验与 `pytest tests/test_platform_rules.py`（t118 更新后全部通过）。
- 业务代码、测试和规则 JSON 已按 t118 更新：`apps/api/app/services/platform_rules.py`、`apps/api/tests/test_platform_rules.py`、两份 `tiktok.rules.json` 同步及 `docs/平台规则/`；详见 `docs/修复-P1-规则.md`。
