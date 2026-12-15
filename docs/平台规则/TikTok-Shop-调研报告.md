# TikTok Shop 平台规则调研报告

- 版本更新（2026-12-15 t118）：机器规则当前为 schema 1.4.0、44 个 `data_requirements`；本报告中的“40 个”为 t69/t75 历史记录，当前契约见 [TikTok-Shop-地区与数据源契约.md](./TikTok-Shop-地区与数据源契约.md)。
- 平台：TikTok Shop（仅此平台，未覆盖 Shopee / Lazada / Amazon）
- 调研范围：东南亚五站（ID / TH / MY / VN / PH）优先，辅以美国站（US）官方政策作为参照；商品发布、禁售/限售、标题/图片/描述、功效与绝对化宣称、促销/价格、知识产权、成分、原产地、尺码标签
- 调研与核实日期：2026-12-14
- 交付物：
  - 中文规则表：[TikTok-Shop-规则表.md](./TikTok-Shop-规则表.md)
  - 机器可读规则：[tiktok.rules.json](./tiktok.rules.json)
  - 地区矩阵与 skipped 数据源契约：[TikTok-Shop-地区与数据源契约.md](./TikTok-Shop-地区与数据源契约.md)
  - 本报告（t69 初版；t75 更新）

## 1. 调研方法与证据边界

1. 先确认现有后端合规引擎的 8 类与数据结构（`apps/api/app/services/compliance.py`、`models.py`），确保规则的 `category` 能直接映射、`condition` 能用可执行字段表达。
2. 从 TikTok Shop 各国卖家中心公开政策页（seller-id.tokopedia.com / seller-my / seller-ph / seller-th / seller-vn / seller-us 的 university/essay 页面）抓取正文，记录页面标题、URL 和页面正文的 `Updated at`。
3. 只把官方页面中明确出现的要求写成规则。对“官方要求明确但需要工程化成阈值/正则”的规则，`confidence` 标为 `interpreted`；对未逐站核实、来源冲突或时效存疑的条目，写入 `pending_confirmations`，不标 `official`。
4. 页面有地区差异时，通过 `region`（主标签）与 `regions_applicable`（实际核实适用市场）同时表达；后端接入请以 `regions_applicable` 过滤。
5. 未凭空补充平台规则。所有规则的 `source_url` 均在来源清单中；每条规则保留 `source_quote` 供复核。

## 2. 产出概览（t75 更新后）

- 规则共 **27 条生效 + 1 条退役**，落在现有 8 类中：
  - `COMPOSITION` 3 条：纤维名称+百分比格式、材质宣称一致性、多层成分标注
  - `SIZE_CHART` 3 条：合身服装尺码表、品类必填测量项、SKU 覆盖与模糊词/模板禁用
  - `ORIGIN` 3 条：原产国属性一致性、印尼 Imported Goods 字段、受管制品类认证
  - `IMAGE` 7 条生效：600×600、9 张方形与主图、视频数量与大小、背景与占比、遮挡/文字水印、真实性、跨字段一致性；`TIKTOK-IMAGE-002`（TH 800×800 旧规则）移入 `retired_rules`
  - `CLAIM_EFFICACY` 3 条：医疗/减肥/抗菌/矫正功效、无证据功效/天然宣称、即时/保证效果与前后对比
  - `ABSOLUTE` 2 条：绝对化/最高级、虚假奖项/认证/品牌关联
  - `PROMO` 3 条：标题促销词、价格透明与划线价、最低价/保价/夸大折扣
  - `IP` 3 条：假货仿品与侵权、品牌授权、站外联系方式/链接/二维码/他平台引用
- 另有 **3 条**未映射 8 类的补充检查：`TIKTOK-TITLE-FORMAT-001`（MY 标题 ≥25 字符）、`TIKTOK-TITLE-FORMAT-002`（多站点标题 ≤255 字符，S17）、`TIKTOK-DESC-FORMAT-001`（描述 ≥30 词）。建议后续单列“上架格式检查”，不与 8 类内容合规混算。
- 每条规则包含：`rule_id`、`platform=tiktok`、`category`、`condition`（type + 阈值/正则/字段/地区子表）、`level`（warn/high）、`message`/`suggestion`（中文）、`source_url`、`source_title`、`source_quote`、`effective_date`、`last_verified`、`region`、`regions_applicable`、`confidence`、`requires_data`、`missing_data_semantics`、`region_notes`，条件式规则另带可选 `empty_data_semantics`。
- 数据契约新增 **40 个 `data_requirements`**（image.*、video.*、price.*、certifications、brand_authorized、content.ocr_text、store.* 等），并给出字段落点、来源、缺失/空值语义。
- JSON 校验：27 条生效规则、8 类齐全、1 条退役、3 条补充检查、21 个来源、8 条 pending（3 已解决、5 待确认）、40 个数据字段；规则 `requires_data` 与 `data_requirements` 引用一致，正则全部可编译，主来源 URL 均在来源清单中。
- `docs/平台规则/tiktok.rules.json` 与后端部署副本 `apps/api/app/data/platform_rules/tiktok.rules.json` 保持同步（相同字节）。

## 3. 地区差异与限制（t75 五国矩阵结论）

完整矩阵见[地区与数据源契约](./TikTok-Shop-地区与数据源契约.md)；下表为结论摘要。

| 项目 | ID | TH | MY | VN | PH | US（参照） |
| --- | --- | --- | --- | --- | --- | --- |
| 通用指南来源/日期 | S02，2026-12-10 | S18，2026-12-09 | S20，2026-03-16 | S12，2026-12-09 | S21，页面未显示日期（PC-008） | S14，2026-12-13 |
| 标题页来源/日期 | S01，2026-12-10 | S19，2026-12-10 | S09，2026-12-10 | 未逐字核对 | S11，2026-12-10 | 见 S14 |
| 图片最小尺寸 | 600×600 | 600×600（旧 800 已退役） | 600×600 | 600×600 | 600×600 | 600×600 |
| 主图背景/占画面/彩色 | 纯色白推荐/≥60%/彩色 | 纯色白推荐/≥60%/彩色（S18 4.5） | 同左 | 同左 | 同左 | 纯白/≥60%/彩色 |
| 视频数量/大小 | ≤1；标题页 100MB，通用指南 5MB | ≤1；标题页 100MB，通用指南 5MB | ≤1；标题页 100MB，通用指南 5MB，Add & Manage 20MB | ≤1；通用指南 5MB | ≤1；标题页 100MB，通用指南 5MB | ≤1 / 5MB |
| 功效/绝对化/促销/知识产权 | S02 + 专门页 S06/S07/S08 | S18 + S19 | S20 | S12 | S21（日期未显示） | S14/S15/S16 |
| 尺码/原产地/认证 | ID S03/S05 完整 | 未逐国核对 | 未逐国核对 | 未逐国核对 | 未逐国核对 | US S14/S15（参照） |

1. **TH 时效（PC-001 已解决）**：TH 2022 旧页 S13 已被 S18（2026-12-09）与 S19（2026-12-10）取代；现行图片要求 ≥600×600、主图纯色（白推荐）、占比 ≥60%、彩色；旧 800×800 规则 `TIKTOK-IMAGE-002` 移入 `retired_rules`。
2. **图片/占比/彩色（PC-003 已解决）**：五国通用商品指南 4.5 均要求图片 ≥600×600、主图纯色（白推荐）、商品占画面 ≥60%、彩色、高清/不同角度/最多 9 张方形；TH 新页 S18/S19 明确包含这些要求。
3. **视频大小冲突（PC-002/PC-007 待确认）**：五国通用指南均写 5MB；ID/MY/PH/TH 标题页写 100MB；MY Add & Manage 写 20MB；VN 只见 5MB。`TIKTOK-IMAGE-004` 统一取最保守的 5MB（`warn`，`interpreted`），未把 5MB 当作已确认的唯一官方上限；需向卖家中心/客服确认后台上传上限。
4. **MY/PH 政策覆盖（PC-004 已解决）**：MY S20 与 PH S21 通用指南含 3.1.2 绝对化、3.1.4 夸大促销价、3.1.5 虚假认证/获奖、3.8 侵权、3.9 站外下单、4.1 标题、4.4 品牌授权、4.5 图片/视频；CLAIM_EFFICACY / ABSOLUTE / PROMO / IP 的 `regions_applicable` 已扩展到五国（具体见 JSON `region_notes`）。
5. **PH 日期（PC-008 待确认）**：S21 页面未显示 `Updated at`；PH 新扩展规则的 `effective_date` 采用主来源页面日期（多为 S18/S12），但 PH 本地适用日期仍待确认，未伪造 PH 专属生效日期。
6. **尺码/原产地/认证（PC-005 待确认）**：ORIGIN 与 SIZE_CHART 仍主要依据 US Product Listing/S14、US Apparel S15、ID Mandatory Attributes S03、ID Size Chart S05；MY/PH/TH/VN 本地法规未逐国核对，不能视为 SEA 通用。
7. **US 参照（PC-006 待确认）**：US 的分层成分、原产国、材质宣称举例、纯白主图等未在 SEA 页面逐字确认；US-only 规则不自动扩展到 SEA。
8. **数据缺失语义**：每条规则列出 `requires_data`、`missing_data_semantics`（条件式规则另带 `empty_data_semantics`）；缺字段时 `skipped`，不得伪造 `pass`。当前后端尚未按 `regions_applicable` 过滤规则，且 `evaluate_platform_rule` 对无数据返回 `pass + 需人工复核`，与契约存在缺口（详见契约第 6 节），本轮不改业务代码。

## 4. 来源清单

| 编号 | 地区 | 页面 Updated at | 页面标题 | URL |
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

> 页面内容为 2026-12-14 抓取；`effective_date` 取页面正文显示的 `Updated at`。S21 页面未显示日期，保留为 null 并标注 `date_status=not_displayed`（PC-008）。S13 为 TH 2022 旧页，仅保留为历史来源并在 `retired_rules` 说明。来源 URL 均为公开卖家中心政策页；不同地区卖家中心的域名/路径参数不同，表中为实际抓取地址。

## 5. 待确认事项（t69 六项处理结果 + 新增）

**已解决（保留历史记录）：**

| 编号 | 事项 | 处理结果 |
| --- | --- | --- |
| PC-001 | TH 页面更新时间 2022-11-09 可能过时 | **已解决**：S13 被 S18（2026-12-09）与 S19（2026-12-10）取代；TH 现行 600×600、60%、彩色；旧 800 规则 `TIKTOK-IMAGE-002` 移入 `retired_rules`。 |
| PC-003 | TH 页面未见 60% 占比与彩色 | **已解决**：S18 4.5 明确 ≥60% 与 “Images must be in colour”；背景为纯色（白推荐）。 |
| PC-004 | MY/PH 专门 claim/absolute/promo/IP 政策未抓取 | **已解决**：MY S20、PH S21 通用指南含 3.1.2/3.1.4/3.1.5/3.8/3.9/4.1/4.4/4.5；相关规则的 `regions_applicable` 已扩展到 MY/PH。 |

**仍待确认（`confidence=pending`，不得写成 official）：**

| 编号 | 事项 | 涉及规则 | 处理建议 |
| --- | --- | --- | --- |
| PC-002 | MY 视频大小三份官方口径冲突：S20 5MB / S09 100MB / S10 20MB | TIKTOK-IMAGE-004 | 暂取最保守 5MB（warn），向卖家中心/客服确认后台上传上限 |
| PC-005 | SEA 各国产地/尺码/认证法规差异未逐国核对 | SIZE_CHART、ORIGIN | 分别抓取 MY/PH/TH/VN 的 Mandatory Attributes / Size Chart 后再扩展 |
| PC-006 | US 细节是否适用于 SEA 未逐字确认 | COMPOSITION-002/003、ORIGIN-001、IMAGE-005 等 | 保持 US 专属标注，不自动扩展到 SEA |
| PC-007 | 五国视频大小通用指南 5MB 与标题页 100MB（/ MY 20MB）冲突 | TIKTOK-IMAGE-004 | 统一保守 5MB（warn），未确认唯一官方上限 |
| PC-008 | PH 通用指南 S21 未显示 Updated at/生效日期 | PH 新扩展的 CLAIM/ABSOLUTE/PROMO/IP 规则 | 向卖家中心确认 PH 适用日期，不伪造 PH 专属日期 |

## 6. 对后端接入的建议

- 规则筛选：按 `regions_applicable`（而非只看 `region`）过滤站点；当前 `apps/api/app/services/platform_rules.py` 的 `evaluate_platform_rules` 尚未按地区过滤，本轮只更新数据契约，未改业务代码。
- 等级映射：沿用现有 `compliance.py` 的 `PENALTY`，`warn` 扣 6 分、`high` 扣 15 分；本表未新增等级。
- 数据缺失：先查 `requires_data`，按 `missing_data_semantics` / `empty_data_semantics` 返回 `skipped`/`pass`/`hit`/`pending`；缺字段不得伪造 `pass`。当前 `evaluate_platform_rule` 对无数据返回 `pass + 需人工复核`，应改造为 `skipped`。
- 需要新增采集的字段（详见契约）：图片宽高、视频数量/大小、`price/currency`、`certifications`、`brand_authorized`、`ocr_text`、店铺/联系方式/链接等；当前 `Product`/`ProductImage` 表缺少这些列，需建模后接入。
- `confidence=interpreted` 的规则建议在 UI/日志中标记“规则口径需人工复核”；`pending_confirmations` 中未解决项不得升级为 official。
- 规则引擎只做提示，不替代人工：材质宣称、品牌授权、证书、AIGC 图片真实性等需要证据的判断应输出“待人工确认”。

## 7. 验收自检

- [x] 规则 27 条生效 + 1 条退役，处于 15–30 条要求内；8 类映射完整；3 条补充检查。
- [x] 每条规则带 rule_id、platform=tiktok、category、condition、level（warn/high）、message、suggestion、source_url、source_title、effective_date、last_verified、region、regions_applicable、confidence、requires_data、missing_data_semantics（条件式规则另带 empty_data_semantics）。
- [x] 无法确认项集中列入 `pending_confirmations` 与第 5 节，未写成 official；已解决项保留 status=resolved。
- [x] JSON 可解析、正则全部可编译、来源 URL 全部在来源清单中；`docs/平台规则/tiktok.rules.json` 与后端副本同步。
- [x] 40 个 `data_requirements` 覆盖 image width/height（上传/生成）、video 数量/大小、price/currency、certifications、brand_authorized、ocr_text、store/contact/链接等，并给出字段落点与来源。
- [x] 未修改业务代码，仅更新 `docs/平台规则/` 下的规则表、调研报告、规则 JSON 并新增地区与数据源契约。
