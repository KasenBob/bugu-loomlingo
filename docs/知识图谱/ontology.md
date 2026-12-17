# 布谷织译知识图谱 ontology（首版契约）

- 状态：draft-contract / 设计稿（本任务只定义契约，不改业务代码、不建库表、不写构建脚本）
- 版本：0.2.0（2026-12-16；增补 BERT KG 抽取训练标签层，生产图谱契约不变）
- 机器可读文件：[ontology.json](ontology.json)（字段、选项、别名与过滤规则以 JSON 为准；本文是阅读与评审入口）
- 来源依据：
  - 标注字段与导出：`apps/api/app/services/annotation.py`
  - 数据模型：`apps/api/app/models.py`
  - 数据管理说明：`docs/交付文档/数据管理说明.md`
  - 平台规则：`docs/平台规则/tiktok.rules.json` 与 `docs/平台规则/TikTok-Shop-地区与数据源契约.md`
  - 知识库示例：`apps/api/app/knowledge/seed_data.py`
  - 计划：`docs/待做清单.md`（P1 · 知识图谱，含“测试集禁止回流”）

## 0. 先读这一页：图谱用来做什么

知识图谱把**已复核的商品标注**和**平台规则/知识库**变成可追溯的三元组，供后续“属性 → 卖点 → 目标市场规则”的检索与提示词使用，而不是替代人工规则或平台审核。三条硬原则：

1. **只从 `reviewed` 标注入图**，且必须通过冻结测试集/划分清单的排除检查；测试集样本不得以节点、边、别名或词表条目的形式回流。
2. **断言必须带证据链**：每条从标注产生的节点/边都要能追到 `annotation_id`、原 JSONL 行、文件 SHA-256、图片 SHA-256、标注人、复核人、复核时间、split 与 manifest 版本。
3. **不知道就留空或拒绝**：没有证据的边不建；没有冻结清单时构建器必须 fail-closed；平台规则的 pending/interpreted 不被改写成 official。

## 1. 节点表（13 类：12 类必需 + Product 支撑）

公共必填字段：`id, type, name, aliases, category, source, confidence`（`aliases` 可为空数组，不能为 null）。各节点另加下表字段；完整枚举与示例见 JSON。

| 节点 type | 中文 | ID 约定 | 业务含义 | 专属必填/关键字段 |
|---|---|---|---|---|
| `Category` | 品类 | `category:bra`、`category:women_panty`、`category:men_panty` | 商品/标注的品类上下文；当前系统三种主品类，其他为标注字段扩展选项 | `value` |
| `Attribute` | 属性 | `attribute:cup`、`attribute:fabric` | 属性定义（cup/strap/lace/fabric/craft/style/selling_points/gusset/waist_type/fit 等），`category` 存属性 key | `value`，共享属性加 `garment_types` |
| `AttributeValue` | 属性值 | `av:cup:no_underwire`、`av:lace:seamless_ice_silk` | 某属性下的规范取值，经受控词表/别名表归一化；同名不同属性不合并 | `value, attribute_key, alias_status`，可带 `is_placeholder` |
| `Material` | 材质 | `material:lace` | 面料/纤维/辅料，来源 `labels.fabric` 规范值与知识库 | `value` |
| `Craft` | 工艺 | `craft:lace_splicing` | 工艺，来源 `labels.craft` 规范值与知识库 | `value` |
| `Style` | 风格 | `style:seamless` | 风格，来源 `labels.style` 规范值 | `value` |
| `SellingPoint` | 卖点 | `selling_point:comfortable` | 卖点，来源 `labels.selling_points`（多选拆分）或知识库 | `value` |
| `Origin` | 产地/产业带 | `origin:CN-GD-PN` | 原产国/地区/产业带（如普宁、广东、中国），不把国家码和工厂地址混为一串 | `value`，可带 `origin_country` |
| `Market` | 目标市场 | `market:tiktok:ID` | 平台 × 地区；`GLOBAL` 是待选占位，不建节点 | `value, platform`，可带 `market_region` |
| `Rule` | 平台规则 | `rule:tiktok:TIKTOK-IMAGE-001` | 镜像 `tiktok.rules.json` 的 active rule；不复制/改写 condition | `value, platform, rule_category, level, regions_applicable, source_url, effective_date, last_verified` |
| `Image` | 图片 | `image:<product_id>:main` 或 `image:<product_id>:<image_id>` | 商品主图/套图，承载标注证据与图片哈希 | `value, image_url, image_kind, product_id, image_sha256` |
| `Annotation` | 标注 | `annotation:<annotation_id>` | 已复核标注样本的证据节点 | `value, annotation_id, product_id, image_id, image_sha256, annotator, reviewer, reviewed_at, annotation_status, source_file, source_row, source_sha256, split, manifest_sha256, extractor_version, ingested_at` |
| `Product`（支撑） | 商品/样衣 | `product:<product_id>` | 承载商品—产地/市场/品类/图片关系；标注数据集商品同样受测试集排除 | `value, sku, title, garment_type` |

说明：
- `source` 枚举：`annotation_jsonl / annotation_db / product_profile / platform_rule / knowledge_base / manual_curation`。
- `confidence` 枚举：`official / interpreted / pending / reviewed / unverified`；平台规则的 `official/interpreted/pending` 原样保留，标注事实用 `reviewed`。
- **`GLOBAL` 不建 `Market` 节点**，也不生成“商品—市场”边；US 是参照市场（与平台规则契约一致），可建 `market:tiktok:US` 但不得视为五国主市场结论。

## 2. 边表（12 类：9 类必需 + 3 条支撑边）

公共必填：`id, type, from, to, source, confidence`。边 ID 约定 `<EDGE_TYPE>:<from_id>|<to_id>`。所有来自标注/商品资料的断言边必须带 `provenance`，见 §4。

| 业务边 | edge type | from → to | 必需/关键字段 | 说明 |
|---|---|---|---|---|
| 图片—属性值 | `IMAGE_SHOWS_ATTRIBUTE_VALUE` | Image → AttributeValue | `provenance, attribute_key` | 由 reviewed 标注 `labels.<非category>` 生成；属性值先归一化；`其他` 占位值不推导卖点 |
| 属性值—属性 | `ATTRIBUTE_VALUE_BELONGS_TO_ATTRIBUTE` | AttributeValue → Attribute | `attribute_key` | 每个属性值归属其属性；同名值按属性分节点 |
| 品类—属性 | `CATEGORY_HAS_ATTRIBUTE` | Category → Attribute | `garment_type` | 来自 `FIELDS_BY_GARMENT`（如 bra 的 cup/strap/lace/fabric/craft/style/selling_points） |
| 属性值—卖点 | `ATTRIBUTE_VALUE_IMPLIES_SELLING_POINT` | AttributeValue → SellingPoint | 公共字段；可选 `knowledge_chunk_id` | 需人工策展或知识库证据，`confidence=interpreted`；**不得**按“所有卖点”批量连线 |
| 工艺—材质 | `CRAFT_USES_MATERIAL` | Craft → Material | 公共字段；可选 `knowledge_chunk_id` | 只记录知识库/人工有依据的关系 |
| 商品—产地 | `PRODUCT_HAS_ORIGIN` | Product → Origin | `provenance, origin_country` | 来自 `products.origin_country` 或已核对资料；再次校验测试集 |
| 商品—市场 | `PRODUCT_TARGETS_MARKET` | Product → Market | `provenance, market_region` | 来自 `products.market_region`；GLOBAL 不建边 |
| 市场—规则 | `MARKET_HAS_RULE` | Market → Rule | `platform, source_url, last_verified`；可选 `source_rule_id, regions_applicable` | 由 Rule 的 `regions_applicable` 展开；不适用的地区不能连 |
| 标注—图片 | `ANNOTATION_REFERENCES_IMAGE` | Annotation → Image | `provenance` | 标注样本与图片证据的关联 |
| 商品—图片（支撑） | `PRODUCT_HAS_IMAGE` | Product → Image | `provenance` | 由 `products.image_url` / `product_images` 生成 |
| 商品—品类（支撑） | `PRODUCT_HAS_CATEGORY` | Product → Category | `provenance, garment_type` | 由 `garment_type` 与 `labels.category` 归一化生成 |
| 标注—商品（支撑） | `ANNOTATION_ABOUT_PRODUCT` | Annotation → Product | `provenance` | 支撑从标注追溯商品的产地/市场/品类 |

商品资料边（`PRODUCT_HAS_ORIGIN`、`PRODUCT_TARGETS_MARKET`、`PRODUCT_HAS_IMAGE`）如果在标注集之外构建，也必须先按同一份测试集清单和 manifest 校验，不能绕过“测试集不回流”。

## 2.1 抽取训练标签层（v0.2.0 增补，v0.2.1 扩肩带/花边，非生产图谱）

路线 A（中文 BERT/RoBERTa 实体识别 + 关系抽取）的数据规范 `docs/知识图谱/model/数据规范.md` 使用一套更细的 token 级标签。为满足“标签必须来自 ontology”的约束，`ontology.json` 在原有生产节点/边之外新增以下 `training_only` 类型；`build_triples.py` 不读取、不生成它们，生产图谱的 13 类节点与 12 条边不变。

| 层 | 类型 |
|---|---|
| 实体（10） | `Product`、`Craft`、`Cup`、`Strap`、`Fabric`、`Trim`、`Feature`、`Scenario`、`Fit`、`Gusset` |
| 关系（9） | `HAS_CRAFT`、`HAS_CUP`、`HAS_STRAP`、`HAS_FABRIC`、`HAS_TRIM`、`HAS_FEATURE`、`HAS_FIT`、`HAS_GUSSET`、`SUITABLE_FOR` |

其中 `Product`、`Craft` 复用生产节点名称；其余 8 个实体类型与 9 个关系类型为训练抽取层新增。训练 JSONL 的实体偏移、`negated` 标记与负样例约定见数据规范与 `docs/知识图谱/model/sample.jsonl`。`Cup` 受控词表仍以 `controlled_vocab.cup` 为准，`无钢圈/无刚圈/无铁圈` 是 `cup=无钢圈` 的别名，训练时可用实体 `value` 存规范值、`text` 保留原文别名。

v0.2.1 新增 `Strap`（肩带：固定/可拆卸/交叉/无肩带，`Product --HAS_STRAP--> Strap`）与 `Trim`（花边/边饰/表面处理：蕾丝/网纱/光面/无痕冰丝，`Product --HAS_TRIM--> Trim`）。两者是结构/材质风格标签，不占用 `Feature`（卖点）或 `Fabric`（面料成分），避免“固定肩带”被标成卖点、“光面”被标成面料。生产图谱 `node_types` 的 13 类核心节点、`edge_types` 的 12 条核心边不变，新增项均 `training_only=true`。

## 3. 字段表

字段定义在 `ontology.json.fields`；下表为逐一说明（`required` 指“使用该字段的结构里必填”，节点/边专属必填见 §1/§2 与 JSON `required`）。`nullable` 默认可空，标注为“必填非空”的字段在对应断言中不允许 null/空串。

| 字段 | 类型 | 必填性 | 说明 |
|---|---|---|---|
| `id` | string | 必填/非空 | 节点/边全局唯一 ID，按 §1 和 §2 的 ID 约定生成 |
| `type` | string | 必填/非空 | node_type 或 edge_type |
| `name` | string | 必填/非空 | 展示名（中文优先）；不承载别名 |
| `aliases` | array<string> | 必填（可为空数组） | 别名列表，不含 canonical name |
| `category` | string | 必填/非空 | 业务上下文：品类、attribute_key、规则类别、image_kind 等 |
| `value` | string | 必填/非空 | 规范化取值（品类名、attribute key、规则 rule_id、地区码、产品 ID、annotation_id 等） |
| `source` | string | 必填/非空 | 来源枚举，见 §1 |
| `confidence` | string | 必填/非空 | `official / interpreted / pending / reviewed / unverified` |
| `confidence_score` | number|null | 可选 | 0–1 数值置信度，仅原数据提供时填 |
| `annotator` | string|null | 断言证据中非空 | 标注人展示名快照（JSONL `labeler`） |
| `annotator_id` | string|null | 可选 | 标注人账号 ID（从 `annotations.labeler_id` 关联） |
| `reviewer` | string|null | 断言证据中非空 | 复核人展示名快照；已审样本非空 |
| `reviewer_id` | string|null | 可选 | 复核人账号 ID（从 `annotations.reviewer_id` 关联） |
| `reviewed_at` | date-time string|null | 断言证据中非空 | 复核时间，必须来自 `annotations.reviewed_at`，不能用 `updated_at` 代替 |
| `image_id` | string|null | 断言证据中非空 | Image 节点 ID；JSONL 未导出，按约定生成并确保一致 |
| `image_sha256` | 64 位 hex|null | 断言证据中非空 | 图片文件内容 SHA-256（不是 URL 字符串 hash） |
| `annotation_id` | string|null | 断言证据中非空 | `annotations.id`；JSONL 当前未导出，必须从数据库补齐，不能伪造 |
| `annotation_status` | string|null | 断言证据中非空 | 只允许 `reviewed` 入图 |
| `product_id` | string|null | 断言证据中非空 | `products.id` |
| `sku` | string|null | Product 必填 | `products.sku` |
| `title` | string|null | Product 必填 | `products.title` |
| `garment_type` | string|null | Product 必填；品类/属性边关键字段 | `bra / women_panty / men_panty` |
| `garment_types` | array<string>|null | 可选 | 共享属性/边适用品类集合 |
| `market_region` | string|null | 可选/市场边必填 | `GLOBAL / ID / TH / MY / VN / PH / US` |
| `origin_country` | string|null | 商品—产地边必填 | 产地文本/代码 |
| `platform` | string|null | Market/Rule 必填 | 平台代码（tiktok 等） |
| `rule_category` | string|null | Rule 必填 | 8 类映射：COMPOSITION/SIZE_CHART/ORIGIN/IMAGE/CLAIM_EFFICACY/ABSOLUTE/PROMO/IP |
| `level` | string|null | Rule 必填 | `warn / high` |
| `regions_applicable` | array<string> | Rule 必填 | 规则适用地区；对齐平台规则 JSON |
| `region` | string|null | Rule 可选 | 规则 JSON 的 `region`（主来源地区/说明） |
| `source_url` | string|null | Rule/MARKET_HAS_RULE 必填 | 官方来源 URL |
| `source_title` | string|null | Rule 可选 | 来源标题 |
| `source_section` | string|null | 可选 | 来源章节 |
| `source_quote` | string|null | 可选 | 来源原文摘录 |
| `effective_date` | string|null | Rule 字段（可空） | 生效/页面更新日期；未知时保留 null/unknown，不伪造 |
| `last_verified` | date string|null | Rule/MARKET_HAS_RULE 必填 | 核验日期 |
| `source_file` | string|null | 断言证据中非空 | 标注 JSONL 源文件路径/名称 |
| `source_row` | integer|null | 断言证据中非空 | JSONL 从 1 开始的行号 |
| `source_sha256` | 64 位 hex|null | 断言证据中非空 | 源 JSONL 文件 SHA-256 |
| `source_table` | string|null | 商品资料 provenance 非空 | 如 `products` |
| `source_column` | string|null | 商品资料 provenance 非空 | 如 `origin_country` |
| `source_updated_at` | date-time string|null | 商品资料 provenance 非空；可选审计 | 源记录 `updated_at`，不等于 `reviewed_at` |
| `source_rule_id` | string|null | 可选 | 引用平台规则 rule_id |
| `knowledge_chunk_id` | string|null | 可选 | 知识库块 ID（如 `KN-FAB-018`） |
| `image_url` | string|null | Image 必填 | 图片地址 |
| `image_kind` | string|null | Image 必填 | `main / upload / selling / material / size / scene` |
| `width_px` | integer|null | 可选 | 图片像素宽，空值不推断 |
| `height_px` | integer|null | 可选 | 图片像素高，空值不推断 |
| `split` | string|null | 断言证据中非空 | `train / val` 可入图；`test / holdout / unassigned` 拒绝 |
| `manifest_sha256` | 64 位 hex|null | 断言证据中非空 | 冻结测试集/划分清单 SHA-256 |
| `extractor_version` | string|null | 断言证据中非空 | 三元组构建器版本 |
| `ingested_at` | date-time string|null | 断言证据中非空 | 入图时间 |
| `attribute_key` | string|null | 相关边/节点 | 属性 key |
| `alias_status` | string|null | AttributeValue 必填 | `canonical / alias / unmapped / ambiguous / other_placeholder` |
| `is_placeholder` | boolean|null | 可选 | “其他”等占位值标记 |
| `derivation` | string|null | 可选 | 推导方式枚举 |
| `evidence_quote` | string|null | 可选 | 支撑边的证据原文 |
| `notes` | string|null | 可选 | 源标注备注，仅审计，不作图谱事实 |
| `review_note` | string|null | 可选 | 源复核意见，仅审计 |
| `from` | string | 边必填/非空 | 起点节点 ID |
| `to` | string | 边必填/非空 | 终点节点 ID |
| `provenance` | object|null | 断言节点/边必填 | 证据链对象，字段见下 |

`provenance` 对象保留的键：`annotation_id, annotation_status, product_id, image_id, image_sha256, annotator, annotator_id, reviewer, reviewer_id, reviewed_at, source_file, source_row, source_sha256, source_table, source_column, source_updated_at, source_rule_id, split, manifest_sha256, extractor_version, ingested_at`。

- 标注断言证据必须非空：`annotation_id, annotation_status, product_id, image_id, image_sha256, annotator, reviewer, reviewed_at, source_file, source_row, source_sha256, split, manifest_sha256, extractor_version, ingested_at`。
- 商品资料 provenance 必须非空：`product_id, split, manifest_sha256, extractor_version, ingested_at, source_table, source_column, source_updated_at`。
- `annotator_id / reviewer_id / notes / review_note` 为可选审计字段；`notes` 和 `review_note` 不能作为事实断言。

## 4. 受控词表与别名表（首版）

完整三品类字段/选项见 `ontology.json.controlled_vocab.annotation_fields_by_garment`，逐条照录 `annotation.py` 的 `ANNOTATION_FIELDS / WOMEN_PANTY_FIELDS / MEN_PANTY_FIELDS`，避免手写漂移。

| 品类 | 标注字段 |
|---|---|
| bra | category, cup, strap, lace, fabric, craft, style, selling_points（多选，` / ` 分隔） |
| women_panty | category, waist_type, fit, fabric, craft, style, gusset, selling_points |
| men_panty | category, waist_type, fit, fabric, craft, style, gusset, selling_points |

### 4.1 别名与归一化规则（首版示例）

| 属性（品类） | canonical | 规范值 | 首版别名 | 不得合并到 |
|---|---|---|---|---|
| cup（bra） | `av:cup:no_underwire` | 无钢圈 | 无刚圈、无铁圈、无钢圈杯、无钢圈设计、no underwire、wire-free | `av:craft:no_underwire` |
| craft（bra） | `av:craft:no_underwire` | 无钢圈 | 无刚圈、无铁圈、无钢圈工艺、no underwire | `av:cup:no_underwire` |
| lace（bra） | `av:lace:seamless_ice_silk` | 无痕冰丝 | 无痕冰丝花边、无痕冰丝款、冰丝无痕、seamless ice silk | style/selling_points 的“无痕”、craft“无痕裁剪”、fabric“冰丝” |
| style（bra） | `av:style:seamless` | 无痕 | 无痕款、无痕风格、seamless | `av:lace:seamless_ice_silk` |
| selling_points（三品类） | `av:selling_points:seamless` | 无痕 | 无痕感、无痕体验 | `av:lace:seamless_ice_silk` |
| craft（women_panty/men_panty） | `av:craft:seamless_cut` | 无痕裁剪 | 无痕剪裁、无痕工艺 | `av:style:seamless` |
| fabric（men_panty） | `av:fabric:ice_silk` | 冰丝 | 冰丝面料、凉感冰丝 | `av:lace:seamless_ice_silk` |
| craft（bra） | `av:craft:jelly_strip_no_underwire` | 果冻条+无钢圈 | 果冻条无钢圈、果冻条+无铁圈、果冻条+无刚圈 | `av:craft:jelly_strip`、`av:craft:no_underwire`（组合值不自动拆边） |
| cup（bra） | `av:cup:full_cup` | 全罩杯 | 全杯、full cup | — |

**归一化流程**
1. 先按 `garment_type` 选字段集；值 `trim`，不改业务语义。
2. 统一全角/半角、大小写、连续空白；`／` 规范为 `/`，但不丢 `/` 两侧内容。
3. 同属性同品类内先精确匹配 canonical，再匹配别名；命中后写 canonical 节点。
4. 匹配上下文键为 `(garment_type, attribute_key, normalized_surface)`；共享属性（fabric/craft/style/selling_points）按 `garment_types` 兼容性查找。
5. **别名不得跨 attribute_key 复用**：cup 的“无钢圈”不能解析成 craft 的“无钢圈”。
6. 同一规范化别名在同一上下文指向多个 canonical 时标 `alias_status=ambiguous`，不自动落边，交人工复核。
7. `其他` 为占位值（`is_placeholder=true`）：不添加别名、不参与卖点推导。
8. 未命中词表的历史自由文本（例如 `3/4杯`、`锦纶 82% / 氨纶 18%`）不丢弃、不强行套枚举：保留为 `av:<attribute_key>:unmapped:<hash8>`，`alias_status=unmapped`，不自动写入别名表，待人工复核。
9. `selling_points` 是**多选**：先按 ` / ` 拆分，再逐项归一化并各自建边；例如 `聚拢 / 透气` 拆成两个卖点值。

## 5. 从标注 JSONL 到图谱：字段映射

当前导出接口：`GET /api/v1/annotations/export`（`annotation.py::submitted_jsonl`，只导出 `status=reviewed`，`application/x-ndjson`，按 `updated_at` 升序）。

| JSONL 字段 | 图谱落点 | 必填 | 说明 |
|---|---|---|---|
| `product_id` | Product.id/value；Annotation/Image/provenance 的 `product_id` | 是 | `product:<product_id>` |
| `sku` | Product.sku | 是 | |
| `title` | Product.title | 是 | |
| `image_url` | Image.image_url / Image.value / Image.name | 是 | 生成 `image:<product_id>:main`；为空拒绝，不造图 |
| `garment_type` | Product.garment_type / category；选标注字段集 | 是 | 未知值拒绝或待人工，不默认成 bra |
| `labels` | category → Category + PRODUCT_HAS_CATEGORY；其他 key → AttributeValue + IMAGE_SHOWS_ATTRIBUTE_VALUE + ATTRIBUTE_VALUE_BELONGS_TO_ATTRIBUTE | 是 | selling_points 拆分；占位值不推卖点 |
| `labeler` | Annotation.annotator / provenance.annotator | 是 | 展示名快照；ID 另关联 |
| `reviewer` | Annotation.reviewer / provenance.reviewer | 是 | 已审非空 |
| `status` | Annotation.annotation_status / provenance.annotation_status | 是 | 只接受 `reviewed` |
| `notes` | Annotation.notes | 否 | 仅审计，不作事实 |
| `updated_at` | Annotation.source_updated_at / provenance.source_updated_at | 否 | **不是 `reviewed_at`** |

**JSONL 缺少但证据链必须补齐的字段**（本任务不改接口，后续构建器/导出扩展处理）：
- `annotation_id`：由 `product_id` 1:1 关联 `annotations.id`（禁止用 product_id/hash 冒充）。
- `reviewed_at`：关联 `annotations.reviewed_at`（不能用 `updated_at`）。
- `annotator_id` / `reviewer_id`：关联 `annotations.labeler_id / reviewer_id`。
- `review_note`：需要审计时关联 `annotations.review_note`。
- `split`：必须来自冻结的测试集/划分 manifest。
- `manifest_sha256`：冻结 manifest 文件 SHA-256。
- `image_sha256`：读取实际图片文件计算，不能只 hash image_url。
- `image_id`：按 `image:<product_id>:main` 约定生成，并保证节点一致。

映射顺序：过滤（§6）→ 建 Annotation/Product/Image/Category → 建 Attribute/AttributeValue 与标注边 → 建证据支撑边 → 最后再用 DB 关联建商品—产地、商品—市场边（GLOBAL 不建边），每一步都再次做测试集命中检查。

## 6. 测试集禁止回流：过滤规则与证据链

当前仓库现实：`models.py` 的 Annotation/Product、`annotation.py::submitted_jsonl` **都没有 split / test_set 字段，也没有找到冻结的测试集清单**。因此首版契约规定：**冻结测试集/划分 manifest 是构建前置条件；缺失、不可解析或未冻结时一律 fail-closed（整批拒绝），不得生成任何节点/边，也不得用“没匹配到”当 pass。** 这一点需要在后续实现任务中提供清单文件和 manifest SHA-256。

### 6.1 入图前的过滤顺序（逐条执行，拒绝原因写入 exclusion log）

| 顺序 | 规则 | reject_code |
|---|---|---|
| 1 | 读取 JSONL，记录 source_file / source_sha256 / source_row；文件或行不可解析则拒绝 | `INVALID_SOURCE_ROW` |
| 2 | 只接受 `status == reviewed`；draft/submitted/rejected 全部拒绝 | `STATUS_NOT_REVIEWED` |
| 3 | 通过 DB 关联确认 `products.dataset_type == annotation`；未知或非 annotation 拒绝 | `DATASET_NOT_ANNOTATION` |
| 4 | 冻结测试集/划分 manifest 必须存在、可解析、带 `manifest_sha256`；否则整批 fail-closed | `MANIFEST_MISSING_OR_UNFROZEN` |
| 5 | 按匹配键与测试集清单比对，**任一命中即拒绝** | `TEST_SET_MATCH` |
| 6 | `split` 只允许 `train / val`；`test / holdout / unassigned` 拒绝 | `SPLIT_NOT_ALLOWED` |
| 7 | 证据链 15 个字段非空（见 §3） | `EVIDENCE_INCOMPLETE` |
| 8 | 复核人不得等于标注人；reviewer 缺失拒绝（复核人不能复核自己标注） | `SELF_REVIEW_OR_MISSING_REVIEWER` |
| 9 | image_sha256 不可用或图片文件缺失拒绝；不能用 URL hash 冒充 | `IMAGE_HASH_UNAVAILABLE` |
| 10 | 同一 product/annotation 重复且 labels 冲突拒绝，保留审计，不静默覆盖 | `CONFLICTING_LABELS` |

`match_keys` 优先级：`image_sha256 > annotation_id > image_id > product_id > sku`。测试集清单必需字段：`record_id, product_id, sku, annotation_id, image_id, image_url, image_sha256, registered_at, manifest_version`（写入 `ontology.json.ingestion_policy.test_set_no_return.test_registry_required_fields`）。**不因为另一键不在清单而放行**。

### 6.2 测试集“禁止回流”的范围

测试集图片/标注不得以任何形式进入图谱，包括：Image、Annotation、Product（测试样本本身）、AttributeValue、SellingPoint、所有关系边、别名/受控词表学习样本、人工策展记录。测试集只用于评分阶段，禁止用于训练、别名扩展、词表扩充、规则校准或负样本监督。

### 6.3 证据链记录（每条断言）

- 标注节点/边 `provenance` 15 个非空字段：`annotation_id, annotation_status, product_id, image_id, image_sha256, annotator, reviewer, reviewed_at, source_file, source_row, source_sha256, split, manifest_sha256, extractor_version, ingested_at`。
- 可选审计：`annotator_id, reviewer_id, source_updated_at, notes, review_note`。
- 规则断言：`source_rule_id, source_url, source_title, source_section, source_quote, effective_date, last_verified, regions_applicable, confidence`。
- 策展断言：`knowledge_chunk_id, source, confidence, derivation`。
- 排除日志（append-only）：`log_id, source_file, source_sha256, source_row, product_id, annotation_id, image_id, image_sha256, reason_code, matched_key, matched_test_record_id, manifest_sha256, decided_at, extractor_version`；只记 ID/hash/原因/命中键与清单版本，**不记录测试集 labels、notes、图片内容**。

## 7. 覆盖清单（对照任务要求）

| 任务要求 | 实现类型 | 状态 |
|---|---|---|
| 品类节点 | `Category` | ✅ |
| 属性节点 | `Attribute` | ✅ |
| 属性值节点 | `AttributeValue` | ✅ |
| 材质节点 | `Material` | ✅ |
| 工艺节点 | `Craft` | ✅ |
| 风格节点 | `Style` | ✅ |
| 卖点节点 | `SellingPoint` | ✅ |
| 产地节点 | `Origin` | ✅ |
| 目标市场节点 | `Market` | ✅ |
| 规则节点 | `Rule` | ✅ |
| 图片节点 | `Image` | ✅ |
| 标注节点 | `Annotation` | ✅ |
| 图片—属性值 | `IMAGE_SHOWS_ATTRIBUTE_VALUE` | ✅ |
| 属性值—属性 | `ATTRIBUTE_VALUE_BELONGS_TO_ATTRIBUTE` | ✅ |
| 品类—属性 | `CATEGORY_HAS_ATTRIBUTE` | ✅ |
| 属性值—卖点 | `ATTRIBUTE_VALUE_IMPLIES_SELLING_POINT` | ✅ |
| 工艺—材质 | `CRAFT_USES_MATERIAL` | ✅ |
| 商品—产地 | `PRODUCT_HAS_ORIGIN` | ✅ |
| 商品—市场 | `PRODUCT_TARGETS_MARKET` | ✅ |
| 市场—规则 | `MARKET_HAS_RULE` | ✅ |
| 标注—图片 | `ANNOTATION_REFERENCES_IMAGE` | ✅ |
| 支撑：商品—图片 / 商品—品类 / 标注—商品 | `PRODUCT_HAS_IMAGE` / `PRODUCT_HAS_CATEGORY` / `ANNOTATION_ABOUT_PRODUCT` | ✅ |

## 8. 待确认与后续实现缺口（如实列出，不伪造）

1. **冻结测试集/划分清单不存在**：当前没有 `split` 字段或清单文件。构建前必须由数据管理任务给出测试集清单路径、冻结方式、manifest SHA-256；否则按 §6 fail-closed。
2. **标注导出缺证据字段**：导出 JSONL 目前不含 `annotation_id / reviewed_at / annotator_id / reviewer_id / review_note`。构建器需通过 `product_id` 关联 `annotations` 表补齐；后续是否扩展导出字段由 API 任务评估。
3. **`products.origin_country` / `market_region` 不是标注 JSONL 字段**：商品—产地/商品—市场边需要 DB 关联 `products`；若样本没有这些字段，则不建对应边（不是编造）。
4. **别名表是首版种子**：当前只覆盖无钢圈/无刚圈/无铁圈、无痕/无痕冰丝等高风险混淆项；全量词表需结合真实标注分布与人工复核扩充，未命中的历史自由文本保持 `unmapped`。
5. **属性值→卖点/工艺→材质的人工策展依据**：知识库示例（如 `KN-CRAFT-021`、`KN-FAB-018`）可作起点，但每条边仍需标注证据或人工确认；当前未自动构建。
6. **ontology 本身是文档契约，不改业务代码**：`scripts/kg/build_triples.py` 与图数据库/存储表结构属于后续任务；本文不定义后端运行时行为。
