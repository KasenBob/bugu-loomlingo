# 知识图谱 ontology 交付报告

- 任务：t97（知识图谱 ontology 表：节点/边/字段与受控词表契约）
- 状态：设计/契约完成；**不改业务代码**
- 日期：2026-12-15

## 1. 交付物

| 文件 | 内容 |
|---|---|
| `docs/知识图谱/ontology.md` | 阅读/评审版：节点表、边表、字段表、受控词表与别名表、测试集禁止回流过滤规则、证据链、JSONL 字段映射、覆盖清单、待确认缺口 |
| `docs/知识图谱/ontology.json` | 机器可读 schema：13 个 `node_types`、12 个 `edge_types`、62 个 `fields`、枚举、受控词表（三品类完整标注字段/选项）、9 条首版别名、入图过滤策略、JSONL 映射、带示例的节点/边 |
| `docs/知识图谱/ontology交付.md` | 本报告 |

本任务仅新增 `docs/知识图谱/` 下文件；未改 `apps/api`、`apps/web` 或其他业务代码。

## 2. 覆盖清单

- **节点（12 类必需 + 1 类支撑）**：`Category`、`Attribute`、`AttributeValue`、`Material`、`Craft`、`Style`、`SellingPoint`、`Origin`、`Market`、`Rule`、`Image`、`Annotation`，加支撑节点 `Product`。
- **边（9 类必需 + 3 条支撑）**：
  - 必需：`IMAGE_SHOWS_ATTRIBUTE_VALUE`（图片-属性值）、`ATTRIBUTE_VALUE_BELONGS_TO_ATTRIBUTE`（属性值-属性）、`CATEGORY_HAS_ATTRIBUTE`（品类-属性）、`ATTRIBUTE_VALUE_IMPLIES_SELLING_POINT`（属性值-卖点）、`CRAFT_USES_MATERIAL`（工艺-材质）、`PRODUCT_HAS_ORIGIN`（商品-产地）、`PRODUCT_TARGETS_MARKET`（商品-市场）、`MARKET_HAS_RULE`（市场-规则）、`ANNOTATION_REFERENCES_IMAGE`（标注-图片）。
  - 支撑：`PRODUCT_HAS_IMAGE`、`PRODUCT_HAS_CATEGORY`、`ANNOTATION_ABOUT_PRODUCT`。
- 任务要求的字段全部定义：`id / type / name / aliases / category / value / source / confidence / annotator / reviewer / reviewed_at / image_id / annotation_id`，并补齐 `provenance` 证据链、`split / manifest_sha256 / extractor_version / ingested_at`、`source_file / source_row / source_sha256`、`image_sha256`、规则来源字段等。

## 3. 关键设计说明

1. **同一词不同属性不合并**：`AttributeValue` 的 ID 含 `attribute_key`（如 `av:cup:no_underwire` 与 `av:craft:no_underwire`），`aliases` 匹配上下文为 `(garment_type, attribute_key, normalized_surface)`；避免把杯型“无钢圈”错误连到工艺“无钢圈”。
2. **首版别名表**：覆盖 无钢圈 / 无刚圈 / 无铁圈、无痕 / 无痕冰丝、无痕裁剪、冰丝、果冻条+无钢圈、全罩杯等高风险混淆项，并逐条写明“不得合并到”。未命中词表的历史自由文本保留为 `unmapped`，不自动写入别名表。
3. **受控词表直接取自唯一字段源**：`ontology.json.controlled_vocab.annotation_fields_by_garment` 与 `apps/api/app/services/annotation.py` 的 `ANNOTATION_FIELDS / WOMEN_PANTY_FIELDS / MEN_PANTY_FIELDS` 逐字段、逐选项比对通过（脚本检查，0 差异）；`selling_points` 标为多选，按 ` / ` 拆分。
4. **测试集禁止回流是硬约束**：入图前必须存在冻结的测试集/划分 manifest（带 `manifest_sha256`）；当前仓库的 Annotation/Product 模型与 JSONL 导出**没有 split/test_set 字段，也没有找到冻结清单**，因此契约规定缺失即 fail-closed（整批拒绝），不伪造、不把“未匹配”当 pass。测试集样本不得进入节点、边、别名/词表学习或人工策展。
5. **证据链齐全**：标注断言必须带 15 个 `provenance` 非空字段（`annotation_id, annotation_status, product_id, image_id, image_sha256, annotator, reviewer, reviewed_at, source_file, source_row, source_sha256, split, manifest_sha256, extractor_version, ingested_at`）；排除日志只记 ID/hash/原因/命中键，不记录测试集 labels/notes/图片内容。
6. **JSONL 映射**：完整映射 11 个导出字段到节点/边字段；明确 JSONL 当前不含 `annotation_id / reviewed_at / annotator_id / reviewer_id / review_note`，需从 `annotations` 表补齐；`updated_at` 不能代替 `reviewed_at`；`split/manifest_sha256` 必须来自冻结 manifest。
7. **规则与知识库对齐**：`Rule` 节点镜像 `docs/平台规则/tiktok.rules.json` 的 active rules，保留 `regions_applicable`、`confidence`、`source_url` 等；示例 `TIKTOK-IMAGE-001` 的标题、level、confidence、region 与规则 JSON 一致（已核对）；`GLOBAL` 不建 Market 节点/边，US 仅作参照。知识库示例（如 `KN-CRAFT-021`、`KN-FAB-018`）可作为工艺-材质/属性值-卖点的人工策展依据，但不自动连线。

## 4. 校验记录

执行环境：`/Users/kasenbob/Documents/DSH/Workplace/布谷织译`

1. `python3 - <<'PY' ... json.loads(ontology.json) ... PY`（校验 JSON 可解析、node/edge 字段均在 fields、示例 type 与字段合法、必需覆盖清单齐全、边端点为已定义节点、provenance 字段均存在）
   - 结果：`OK nodes 13 edges 12 fields 62 aliases 9 errors 0`；`doc coverage rows OK`
2. `python3` AST 比对脚本（将 `annotation.py` 三个 `*_FIELDS` 的 label/options 与 `controlled_vocab.annotation_fields_by_garment` 逐项比较）
   - 结果：`OK`
3. `python3 - <<'PY' ... json.loads(docs/平台规则/tiktok.rules.json) ... PY` 核对规则示例 `TIKTOK-IMAGE-001` 的 `title/level/confidence/region/regions_applicable` 与规则 JSON 一致
   - 结果：一致（`level=high`、`confidence=official`、`region=SEA`，`regions_applicable=ID/MY/PH/TH/VN`）
4. `grep` 核对知识库 seed 中 `KN-FAB-018`、`KN-CRAFT-021`、`KN-FAB-012`、`KN-COMP-003` 存在
   - 结果：存在
5. 文件范围检查：`git status --short -- docs/知识图谱`
   - 结果：仅 `?? docs/知识图谱/`（本任务新增 3 个文档文件）；未改动业务代码。

## 5. 待确认 / 后续任务（不在本任务内实现）

1. 冻结测试集/划分清单文件及 manifest 生成方式（当前缺失；需数据管理任务提供后，构建器才能上线）。
2. 标注 JSONL 证据字段补齐方案：构建期关联 `annotations` 表（`annotation_id/reviewed_at/labeler_id/reviewer_id/review_note`），或后续扩展导出接口字段。
3. 商品—产地、商品—市场边的 DB 数据覆盖与缺失时不建边的行为确认（当前契约已规定缺失不造数据）。
4. 全量受控词表/别名表扩充与人工复核流程；首版仅覆盖高风险同义/近义混淆项。
5. 后续实现任务：`scripts/kg/build_triples.py`、图存储/查询表结构与测试；本任务只交契约。
