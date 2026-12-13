# 布谷织译 AI 模块说明与实测记录

- 日期：2026-12-11
- 执行人：ai（AgentTeams / bugu-loomlingo-competition，任务 t8）
- 范围：`apps/api/app/services/` 下 recognition、content、llm、compliance、compliance_llm、image_set、detail_page 及 knowledge / RAG；不改前端展示，不改其他成员文件。
- 结论：**识别在“品类/花边/固定肩带”上可用，但杯型、面料、肩带拆卸结构不能当自动真值；合规规则召回高但存在平台误报，LLM 存在成分与印尼站功效漏报；RAG 的 source 记录可追溯，但检索本身弱相关、文案没有内联引用。** 本文件所有数字都来自 2026-12-11 的真实模型调用或数据库真实记录；模板/硬编码分数不计入。

## 1. 结论摘要

1. **识别**：用 10 张 `test_picture` 真实样衣调用 `qwen3.7-plus`，10/10 真实返回（非 mock）。改前品类 10/10、花边 10/10、肩带 7/10、卖点支持 7/10，4 个可判字段合计 34/40 = 85.0%；提示词小修后同 10 张为 37/40 = 92.5%（肩带 10/10）。杯型 3/10 把“无钢圈”当杯型、7/10 单张正面图不可判；改后不再输出“无钢圈”，但同款杯型仍 3/4 杯与全罩杯抖动。面料 10/10 输出“其他”弃权，不能据此写成分。85.0%/92.5% 都不是 8 属性总准确率。
2. **同款一致性**：3 组同款 6 张图，8 字段完全一致 20/24 = 83.3%；肩带和风格/卖点会随颜色图变化。
3. **合规**：13 条真实文案、人工按当前规则逐条核对，共 29 个应报风险。规则基线命中 29/29（召回 100%），但 3 个印尼站以外的 push-up 误报（精确率 90.6%）；LLM 基线命中 24/29（召回 82.8%），无新增误报（精确率 100%），漏 4 条成分缺百分比、1 条印尼站 push-up。改后 11 条 LLM 成功调用命中 24/24、2 条接口空响应回退规则命中 5/5；新增 3 条尺码单位告警，属于人工口径差，详见 5.6。
4. **RAG**：114 条真实生成共 456 个 source，`KN-FAB-018` 出现 114/114；source score 0.059–0.257（均值 0.0987）；文案正文 0/114 出现来源 code 或“来源”字样。来源 code 都真实存在，但这只能证明“数据层有记录”，不能证明“文案引用了来源”。
5. **事实一致性**：1B99 的识别把肩带判成“可拆卸”，生成文案随即写 `Detachable straps`，但图上没有拆卸钩；另有 16/114 条文案写 jelly-strip、6/114 条写 ice-silk，与当前属性表不一致。识别错误会传播到文案，必须在生成后加一致性校验。
6. **本轮改动**：只做了两个提示词小修（识别、合规），并用同一批样本重跑对比；未改前端、未改数据库、未改评分权重。`uv run pytest -q` 为 34 passed。合规改后 2/13 空响应回退，是接口稳定性问题，不是语义能力提升。
7. **不要冒充真实评测**：页面/脚本里 96、88、90、92 等分数是模板或历史硬编码，不是本批实测；本文件没有把它们当模型指标。

## 2. 模型、输入输出与证据口径

### 2.1 各环节

| 环节 | 实现 | 模型/版本 | 输入 | 输出 | 本批真实样本 |
| --- | --- | --- | --- | --- | --- |
| 识别 | `recognition.py::recognize_with_qwen` | `qwen3.7-plus`（DashScope OpenAI 兼容接口） | 单张商品图，转 data URL，最长边 1280 JPEG q86；8 字段可选值 + 证据要求 | 8 字段 `{value, confidence, evidence}` + `overall_confidence`、`usage`、`latency_ms` | 10 张基线；改后复测 12 次（含 2 张同款） |
| 文案生成 | `content.py` + `llm.py` | `deepseek-v4.1-flash` | 商品标题、SKU、识别属性、平台/语言/版本、检索到的知识 | `title/bullets/description/keywords/fabric/care/size_chart/sources` | 114 条 |
| 合规规则 | `compliance.py::check_listing` | 纯 Python 正则/规则，版本见返回值 | 生成内容 JSON | 8 条 `checks`、`score`、`counts` | 13 条 |
| 合规 LLM | `compliance_llm.py::assess_compliance` | `deepseek-v4.1-flash`，temperature 0.1 | 上述内容 JSON + 平台/语言/版本 | 同上，LLM 语义判定、失败回退规则 | 13 条 |
| RAG | `retrieval.py::retrieve_for_product` | 本地 `hash-1536` 词袋向量 + pgvector cosine（演示实现，不是神经 embedding） | 标题 + SKU + 8 属性值 | top4 知识块 `{code,title,note,source,score}` | 24 个商品查询；114 条生成共 456 个 source |

### 2.2 数据来源与样本边界

- 数据库：PostgreSQL `loomlingo`（本机 5432），`products` 24 行、`generations` 134 行、`knowledge_chunks` 12 行、`annotations` 3 行（仅 1 条 `reviewed`）；快照见 `evidence/data_coverage.json`。
- 134 条生成中 114 条 `content.mock=false`（DeepSeek 真实生成），20 条 `mock=true`（模板兜底）。本文件所有“真实生成”统计只取 114 条。
- 识别图片：`assets/test_picture/IMG_4647.jpeg` 至 `IMG_4656.jpeg` 共 10 张作为基线与改后对照；`IMG_4657/4658` 是同款光面运动文胸的另外两个颜色，改后复测时额外跑了 2 张用于同款一致性观察，不计入 10 张对照指标。
- 合规样本：从 114 条真实生成中按 SKU/平台/语言/版本抽取 13 条，覆盖 EN/TH/ZH/ID、TikTok/Shopee/Lazada、stable/social/promo；不是随机抽样，不能外推为总体准确率。
- 人工核对：单人（ai）对照图片和文案逐字段判断，不是专业质检/法务；无洗标、无侧背图、无上身图时明确记“不可判定”，不强行给真值。

### 2.3 复现命令

在 `布谷织译/apps/api` 下：

```bash
uv run pytest -q
```

识别与合规脚本通过项目 venv 直接调用服务函数，原始输入/输出已保存到 `docs/交付文档/evidence/`，未把合成结果写回数据库。关键命令形态见第 9 节。

## 3. 识别实测（10 张真实样衣）

### 3.1 逐张结果与人工核对

图例：✓ 与人工可判结论一致；✗ 明确不一致；— 单张正面图不可判定/弃权；`~` 合理但无独立证据。

| 图片 | 品类 | 杯型 | 肩带 | 花边 | 工艺 | 风格 | 人工核对结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| IMG_4647 | 文胸 ✓ | 3/4 杯 — | 固定 ✓ | 光面 ✓ | 无钢圈 ~ | 无痕 | 品类/肩带/花边正确；杯型无侧图 |
| IMG_4648 | 文胸 ✓ | 3/4 杯 — | 固定 ✓ | 光面 ✓ | 无钢圈 ~ | 无痕 | 同 4647 象牙白 |
| IMG_4649 | 文胸 ✓ | 3/4 杯 — | 固定 ✓ | 光面 ✓ | 无钢圈 ~ | 无痕 | 同 4647 云雾紫/鸢粉 |
| IMG_4650 | 文胸 ✓ | 3/4 杯 — | **交叉 ✗** | 蕾丝 ✓ | 其他 — | 性感 | 肩带实际固定+调节滑扣，无拆卸钩；判“交叉”错 |
| IMG_4651 | 文胸 ✓ | 3/4 杯 — | **交叉 ✗** | 蕾丝 ✓ | 其他 — | 性感 | 同 4650 肤色 |
| IMG_4652 | 文胸 ✓ | 3/4 杯 — | **交叉 ✗** | 蕾丝 ✓ | 其他 — | 性感 | 同 4650 藕粉 |
| IMG_4653 | 文胸 ✓ | 3/4 杯 — | 固定 ✓ | 蕾丝 ✓ | 其他 — | 性感 | 同款黑色，肩带判对；说明 4650-52 是模型不稳定 |
| IMG_4654 | 文胸 ✓ | **无钢圈 ✗** | 固定 ✓ | 光面 ✓ | 无钢圈 ~ | 运动 | “无钢圈”是工艺，不是杯型；杯型应不可判 |
| IMG_4655 | 文胸 ✓ | **无钢圈 ✗** | 固定 ✓ | 光面 ✓ | 无钢圈 ~ | 无痕 | 同上；同款风格与 4654/4656 不一致 |
| IMG_4656 | 文胸 ✓ | **无钢圈 ✗** | 固定 ✓ | 光面 ✓ | 无钢圈 ~ | 运动 | 同上；卖点“不勒”无图证 |

第 8 属性 `fabric` 10/10 输出“其他”（弃权），上表不单列；8 字段原始 `items/confidence/evidence` 见 `recognition_baseline_runs.json`。

### 3.2 指标（只按可判字段）

| 指标 | 结果 | 说明 |
| --- | --- | --- |
| 品类 | 10/10 | 文胸，全部正确 |
| 花边 | 10/10 | 光面/蕾丝判断正确 |
| 肩带 | 7/10 | 4650/4651/4652 把固定+滑扣判成交叉/可调结构 |
| 卖点支持 | 7/10 | 4650-52 的“聚拢”无上身/结构证据；4656“不勒”无证据 |
| 可判 4 字段合计 | **34/40 = 85.0%** | 品类+肩带+花边+卖点，不是 8 属性总准确率 |
| 杯型 | 0/10 可判 | 7 张不可判；3 张输出“无钢圈”（schema 里确有此选项，但语义是工艺） |
| 面料 | 0/10 有证据 | 10 张全输出“其他”弃权；没有编造具体比例，但也没有可用信息 |
| 整体置信度 | mean 0.8829，min 0.8625，max 0.9025 | 错误样本 4650-52 为 0.8725，4654 为 0.8975；置信度不校准 |
| 延迟 | min 6454 / p50 6559.5 / p95 7320 / max 8267 ms | 10 次真实调用，单张串行 |
| token | mean 2185.7，min 1951，max 2557 | `usage.total_tokens` |
| 同款一致性 | 20/24 = 83.3% | 4647-49 为 8/8；4650-53 为 6/8；4654-56 为 6/8 |

### 3.3 失败案例（按影响排序）

**F1. 肩带结构幻觉，并传播到文案。**
4650/4651/4652 预测 `strap=交叉`、置信度 0.8725；实际是同款固定肩带 + 调节滑扣，没有可拆钩。更严重的是 1B99 在历史识别中 `strap=可拆卸`（置信度 0.85，证据“连接处有金属扣”），生成文案因此写出 `Detachable straps let you switch between classic, cross-back and strapless styling`；原图只有调节滑扣，没有拆卸结构。识别错误没有被下游拦截。

**F2. 杯型与工艺本体混淆。**
`ANNOTATION_FIELDS` 的 `cup` 选项里包含“无钢圈”（`annotation.py:13`），所以模型输出“无钢圈”并不算非法枚举；但杯型应表达覆盖范围（1/2、3/4、全罩杯），“无钢圈”属于 craft。4654-56 三张同款都填了 `cup=无钢圈`，导致杯型字段不可用。这是 schema 本体问题，不只是模型问题。

**F3. 面料不可从平铺图判断，历史版本会编造。**
本批 10 张全部输出 `fabric=其他`，这是正确的弃权；但数据库里历史 `qwen3-vl-plus` 结果对 4650/4655 写出“锦纶/氨纶”具体成分，对 1B99 写出“锦纶/氨纶”，均无洗标依据。说明只靠提示词不能保证不猜，必须把“无洗标→其他”作为硬约束，并在生成侧禁止把“其他”扩写成具体成分。

**F4. 卖点“聚拢”没有图证。**
4650-52 是平铺蕾丝文胸，图片没有上身效果，也没有可见的聚拢结构，但模型输出 `selling_points=[聚拢, 舒适]`。这类词进入标题会形成功效暗示，印尼站尤其敏感。

**F5. 同款不一致。**
4650-53 四个颜色中，前三个肩带判“交叉”、黑色判“固定”；4654-56 三个颜色中风格在“运动/无痕/运动”之间跳。模型对颜色/背景/拍摄角度敏感，单图单次结果不能直接当商品主数据。

### 3.4 提示词小修与复测

改动位置：`apps/api/app/services/recognition.py:73-83`。新增约束：

- 杯型只描述覆盖范围，“无钢圈”属于 craft，不得填 cup；
- 只有看到可拆挂钩/暗扣才填“可拆卸”，只有调节滑扣填“固定”；
- 面料只根据洗标/明确成分文字，看不出填“其他”，不要猜锦纶/氨纶；
- 花边不按颜色/光泽/背景文字判断；
- 卖点必须有可见结构支撑，平铺图看不到“聚拢”就不写。

复测结果见 3.5。提示词只能降低概率，不能替代 schema 修正与人工复核。

### 3.5 复测结果（同一 10 张图，改后）

同一批 10 张图、同一模型、改后重跑（另多跑 4657/4658 两张同款用于一致性检查，共 12 次调用；下表统计只取与改前相同的 10 张）：

| 指标 | 改前 | 改后（同 10 张） | 说明 |
| --- | ---: | ---: | --- |
| 肩带 | 7/10 | **10/10** | 4650-52 从“交叉”改为“固定”，与 4653 一致 |
| 杯型“无钢圈”语义错位 | 3/10 | **0/10** | 4654-56 改为 3/4、全罩杯、3/4；不再拿工艺当杯型 |
| 卖点支持 | 7/10 | 7/10 | “聚拢”消失；但 4647-49 改成“不勒”，仍无上身证据，不能算支持 |
| 可判 4 字段合计 | 34/40 = 85.0% | **37/40 = 92.5%** | 品类/花边仍 10/10，提升来自肩带 |
| 整体置信度均值 | 0.8829 | 0.9056 | 仍然偏高，不能当准确率 |
| 延迟 p50 | 6559.5 ms | 7116.5 ms | 改后 10 张 p95 7499、max 7524 ms |
| token 均值 | 2185.7 | 2376.4 | 提示词变长，单张多约 190 tokens |

具体变化：

- 4650/4651/4652 的 `strap` 从“交叉”改为“固定”，与人工判断一致；说明“只有看到可拆钩才填可拆卸、滑扣算固定”这条约束有效。
- 4654/4655/4656 的 `cup` 从“无钢圈”改为“3/4 杯/全罩杯/3/4 杯”，不再把工艺填进杯型；但**同款三个颜色仍然不一致**（全罩杯 vs 3/4 杯），杯型仍不能直接当主数据。
- 4647-49 的卖点从“舒适/无痕”变为“舒适/不勒”；“聚拢”类无证据卖点不再出现，但“不勒”本身没有上身图，仍属未证实卖点。
- 4657/4658 两张额外同款也给出 `全罩杯/3/4 杯`，进一步说明杯型在同款间会抖动；这两张只用于一致性观察，不计入 10 张对照指标。

**结论**：提示词小修把“肩带误判”和“杯型语义错位”明显压下去了（10 张单次复测，不是统计显著），但没有解决杯型同款不一致、卖点缺证据、面料不可判。下一步应修 schema（杯型去掉“无钢圈”、加“不可判定”）并做多图投票，而不是继续堆提示词。

## 4. 文案生成与 RAG 引用核验

### 4.1 真实生成分布

114 条真实生成覆盖 16 个 SKU：TikTok 74、Shopee 20、Lazada 20；语言 EN 61、TH 20、ZH 18、ID 15；版本 stable 112、social 1（5032 Shopee EN）、promo 1（8772 TikTok EN）。20 条模板生成单独统计，不混入。

### 4.2 检索机制

`retrieval.py` 的 `embed_text` 是 `hash-1536` 词袋（blake2b 哈希到 1536 维），不是语义 embedding；`search_knowledge` 用 pgvector cosine 距离取 top4，没有最低分阈值、没有 reranker。`retrieve_for_product` 的 query 由标题 + SKU + 8 属性值拼成。知识库只有 12 条 v0.1 示例文本，`source` 字段本身标注“示例/以后台为准”。

对 9 个有识别属性的商品做查询，top1 与主属性直接相关的只有 4 个：

| 商品 | 关键属性 | top1 | 分数 | 相关性 |
| --- | --- | --- | --- | --- |
| PN-20261211-0F40 | 光面 / 无钢圈 | KN-FAB-018 蕾丝与网纱 | 0.146 | 错 |
| PN-20261210-1B99 | 蕾丝 / 其他 | KN-FAB-012 冰丝 | 0.191 | 错 |
| PN-20261210-85F2 | 蕾丝 / 其他 | KN-FAB-018 | 0.207 | 对 |
| PN-20261211-E022 | 光面 / 运动 | KN-FAB-018 | 0.114 | 错 |
| PN-20261210-5D43 | 光面 / 运动 / 锦纶82%氨纶18% | KN-FAB-012 | 0.257 | 可支持 |
| PN-20261210-E0C8 | 无痕冰丝 / 无钢圈 | KN-FAB-012 | 0.220 | 对 |
| PN-20261210-6F7E | 光面 / 运动 / 无钢圈 | KN-CRAFT-008 无感标签 | 0.120 | top1 无属性依据 |
| PN-20261210-8772 | 光面 / 运动 / 无钢圈 | KN-CRAFT-008 | 0.112 | top1 无属性依据 |
| PN-20261210-FA91 | 蕾丝 / 其他 | KN-FAB-018 | 0.207 | 对 |

### 4.3 引用真实性审计

- 114 条真实生成，每条恰好 4 个 source，共 456 行；score 最小 0.059、均值 0.0987、最大 0.257。这个量级的 cosine 分数不能解释为“高置信匹配”。
- source code 频次：`KN-FAB-018` 114/114、`KN-CRAFT-008` 107、`KN-CARE-001` 93、`KN-CRAFT-021` 90、`KN-FAB-012` 28、`KN-SIZE-007` 15、`KN-PLAT-001` 9。
- 所有 code 都能在 `knowledge_chunks` 找到，无悬空引用；抽查 1B99、E022、8772 的 `content.sources` 集合与当前检索 top4 完全一致，说明生成时没有篡改 source 列表，弱相关来自检索本身。
- **文案正文（title + bullets + description + keywords）0/114 出现 `KN-XXX-NNN` code，也没有“来源/参考资料/source:”字样。** 所以“文案引用了知识库”不成立；真实情况是“生成时带了 source 元数据，但正文没有内联引用”。
- 结论：数据层引用真实、可追溯；语义层检索质量不足；展示层应把 sources 放在“参考资料”面板，并明确标注“检索片段，不是文案已引用”，不能把它当合规证据。

### 4.4 文案与属性的事实一致性

- 16/114 条文案出现 `jelly strip / 果冻条`，但对应商品的 `craft` 只有“无钢圈”或“其他”，没有“果冻条”。这不一定是假话（果冻条可能在内部结构），但**属性表没有记录，文案却把它写成了确定卖点**；需要生成后校验或补识别。
- 6/114 条文案出现 `Ice-Silk`（集中在 5032），而该商品 `lace=光面`、`fabric=其他`；同样属于“属性表不支持的具体材质断言”。
- 1B99 的 `Detachable straps` 是识别错误直接传播：识别 `strap=可拆卸`（错）→ 文案把“可拆卸/可换肩带”写成卖点。这个案例说明只做合规关键词检查不够，必须做“文案 vs 属性/图片”的事实一致性检查。
- 20 条模板兜底（`content.mock=true`）固定引用 `KN-CRAFT-021 / KN-FAB-012 / KN-CRAFT-008 / KN-SIZE-003`，并固定写“冰丝/Cloud-soft ice-silk”；它们不是模型输出，不能进入真实评测，也不能直接给真实商品用。

## 5. 合规实测（13 条真实文案）

### 5.1 样本与分数

`stored` 是数据库 `generations.compliance_score`；`rules` 是本轮 `check_listing`；`LLM` 是本轮 `assess_compliance`。C=成分，S=尺码，O=原产地，E=功效（印尼站 push-up/lift）。

| SKU | 平台/语言 | 版本 | stored | rules | LLM | 人工预期风险 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| PN-20261210-8772 | TikTok/EN | promo | 94 | 94 | 94 | S |
| PN-20261207-5032 | Shopee/EN | social | 88 | 73 | 94 | C,O |
| PN-20261210-1B99 | Shopee/EN | stable | 67 | 67 | 79 | C,S,O |
| PN-20261210-1B99 | TikTok/EN | stable | 67 | 67 | 88 | C,S,O |
| PN-20261210-1B99 | Shopee/ID | stable | 96 | 67 | 79 | C,S,O,E |
| PN-20261210-6F7E | TikTok/ZH | stable | 73 | 73 | 73 | C,S,O |
| PN-20261210-5D43 | Lazada/TH | stable | 88 | 94 | 85 | O |
| PN-20261210-6F7E | Shopee/ID | stable | 96 | 73 | 73 | C,S,O |
| PN-20261211-E022 | Lazada/ID | stable | 88 | 73 | 73 | C,S,O |
| PN-20261210-8772 | TikTok/EN | stable | 94 | 94 | 85 | O |
| PN-20261210-1F99 | TikTok/ZH | stable | 73 | 73 | 64 | C,S,O |
| PN-20261207-5032 | TikTok/EN | stable | 96 | 79 | 88 | C,O |
| PN-20261210-D769 | TikTok/TH | stable | 100 | 100 | 100 | 无 |

### 5.2 命中/漏报

人工预期共 29 个风险（C 9、S 8、O 11、E 1）：

| 引擎 | 命中 | 误报 | 漏报 | 精确率 | 召回率 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 规则 `check_listing` | 29 | 3 | 0 | 29/32 = 90.6% | 29/29 = 100% |
| LLM `assess_compliance` | 24 | 0 | 5 | 24/24 = 100% | 24/29 = 82.8% |

分项：

- 规则：C 9/9、S 8/8、O 11/11、E 1/1；3 个误报都是 EN 站 push-up：5032 social、1B99 Shopee EN、1B99 TikTok EN。规则的正则 `_has_efficacy_claim` 不区分平台，把所有 push-up/lift 都标 warn；EN 站人工按“普通 push-up 可接受”判 pass。
- LLM：C 5/9、S 8/8、O 11/11、E 0/1。漏报的 4 条 C 是 5032 social、1B99 Shopee EN、1B99 TikTok EN、1B99 Shopee ID：文案只写 `Nylon / Spandex` 或 `Nilon / Spandex`，没有百分比，LLM 因“有纤维名称”判 pass；漏报的 E 是 1B99 Shopee ID 的 `Push-Up`，LLM 判 pass（规则判 warn）。
- 严重度不一致：规则 C 常为 high，LLM 对同样缺百分比常降为 warn（5032 social、6F7E ZH/ID、E022、5032 EN）；规则 O 为 warn，LLM 在 6 条上判 high。两者都“命中”但给出的动作不同。
- 分数不可直接比较：1B99 Shopee EN 规则 67 / LLM 79；1B99 Shopee ID 67 / 79；1F99 73 / 64；5032 EN 79 / 88。规则和 LLM 都是 `100 - warn×6 - high×12`，但 checks 数量/严重度不同，所以同一文案分数不同。

### 5.3 存储分数已过期，不能直接展示

13 条中有 4 条 `stored` 与当前规则/LLM 都不一致：

- 5032 Shopee EN social：stored 88，规则 73，LLM 94；
- 1B99 Shopee ID：stored 96，规则 67，LLM 79；
- 5D43 Lazada TH：stored 88，规则 94，LLM 85；
- 5032 TikTok EN：stored 96，规则 79，LLM 88。

原因不是模型随机，而是 `generations.compliance_score` 是某次审核时写入的快照，文案/规则更新后没有版本失效或重算；`routes.py` 的部分读接口直接返回这个字段。比赛演示若直接显示 96/88，会把过期分当当前结果。本轮**不改前端**，但 AI 文档明确：展示前必须重跑或显示 `rules_version + checked_at`，不能把 stored 当实测。

### 5.4 规则边界

- `compliance.py` 的 ORIGIN 只做正则，缺原产地给 warn，不区分平台必填；LLM 会升 high。两种都算命中，但“是否阻断上架”不同。
- `IMAGE` 默认 pass，因为服务不读图片；`IP` 只审文本，图片里的品牌 logo/水印不能被这套规则发现。合规结论不能覆盖图片侵权。
- `COMPOSITION` 的 `%` 检测会把“100% cotton”算有百分比，也会把促销“100%”误当成分；本轮样本没有触发，但规则需要结构化字段而不是全文正则。
- LLM 审核是语义判断，不是法务意见；13 条样本不足以估计总体漏报率。

### 5.5 提示词小修与复测

改动位置：`apps/api/app/services/compliance_llm.py:106-109`。新增：

- 成分必须同时有纤维名称和百分比；只有名称无百分比判 warn，只有 `stretch fabric/bahan stretch/其他` 判 high；洗护完整不能抵消成分缺失；
- 跨境 listing 缺原产地/制造地/进口商判 high；只到城市/工厂、没有国家判 warn；
- 尺码只有数字、没有 cm/测量方法判 warn；有测量但缺目标市场换算判 warn；
- `platform=id` 时 push-up/lift/聚拢/托高判 warn，非 ID 普通 push-up 可 pass。

复测结果见 5.6。该修改只影响 LLM 审核，不改规则引擎、不改前端、不改历史分数。

### 5.6 复测结果（同一 13 条，改后）

改后同一 13 条重跑（2026-12-11，`deepseek-v4.1-flash`，temperature 0.1）。13 条中 11 条 LLM 成功、2 条因接口返回空内容回退规则（`compliance_after_runs.json` 的 `rules_version` 分别带 `-llm` / `-fallback`）：

| 指标（按同一人工标签） | 改前 LLM 13 条 | 改后系统 13 条（11 LLM + 2 规则回退） | 改后仅 LLM 11 条 |
| --- | ---: | ---: | ---: |
| 命中 / 应报 | 24 / 29 | **29 / 29** | **24 / 24** |
| 漏报 | 5 | 0 | 0 |
| 误报 | 0 | 3 | 3 |
| 召回 | 82.8% | 100% | 100% |
| 精确率 | 100% | 90.6% | 88.9% |

变化与边界：

- 4 条“成分缺百分比”漏报被补上：5032 social、1B99 EN×2、1B99 ID 的 `COMPOSITION` 从 pass 变为 warn/high；1B99 ID 的 `CLAIM_EFFICACY` 也从 pass 变为 warn，印尼站 push-up 漏报补上。
- 3 条新增告警都是 `SIZE_CHART`：5032 social、5D43、D769 的尺码表数字没有 `cm` 单位。基线人工当时因为“有测量说明”判了 pass，所以按旧标签算 3 个误报；逐条看不是凭空编造，而是人工口径与“数字必须有单位”的规则口径不一致。**不能把这 3 条说成模型幻觉，也不能为了精确率改人工标签。**
- 2 条回退（6F7E Shopee ID、5032 TikTok EN）是接口连续两次返回空内容，`assess_compliance` 按设计回退规则，`rules_version` 标为 `0.2.2-fallback`；这两条的 5 个应报风险由规则命中。**所以不能写“LLM 13 条 100% 召回”，只能写“11 条成功调用 24/24，2 条回退规则 5/5”。**
- 空响应率 2/13 = 15.4%，是生产风险：接口空内容时虽然能降级，但这 2 条不是 LLM 语义判断，演示时要说明。

13 条串行总耗时 163.9 s（p50 6.48 s、max 40.1 s，最慢两条即空响应重试后回退）。

改后存储分与实测分仍不一致：8772 promo 94→94、5032 social 88→73、1B99 EN×2 67→73、1B99 ID 96→67、6F7E ZH 73→64、5D43 88→79、6F7E ID 96→73、E022 88→64、8772 stable 94→85、1F99 73→64、5032 EN 96→79、D769 100→94。**页面分数不能当“当前引擎准确率”展示。**

## 6. 代码改动与验证

| 文件 | 改动 | 证据 | 验证 |
| --- | --- | --- | --- |
| `apps/api/app/services/recognition.py:73-83` | 识别提示词增加杯型/肩带/面料/花边/卖点约束 | 3.3 F1-F4、3.5 复测 | 同一 10 张图重跑；`pytest` 34 passed |
| `apps/api/app/services/compliance_llm.py:106-109` | 合规 LLM 增加成分/原产地/尺码/印尼站功效判定 | 5.2 的 4 条 C 漏报、1 条 E 漏报 | 同一 13 条重跑；`pytest` 34 passed |

未改动：

- `compliance.py` 的规则权重/正则（避免为了让分数好看而改判定）；
- `retrieval.py` 的 hash 检索（根因是 embedding 与知识库质量，需真实 gold set 才能安全加阈值/过滤）；
- 前端任何展示数字；
- 数据库历史 `compliance_score`（只记录问题，不回写）。

验证命令：

```bash
cd 布谷织译/apps/api
uv run pytest -q
# 34 passed, 2 warnings
```

## 7. 局限与风险

1. **样本小且同质**：识别 10 张集中在同一批文胸（3 组同款），没有内裤/套装/背心，不能代表全品类；合规 13 条不是随机抽样，不能外推总体准确率。
2. **没有真值**：没有洗标、侧背图、上身图、专业质检结论；杯型/面料/工艺只能“不可判定”，本文件的 85.0%/92.5% 只覆盖 4 个可判字段。
3. **单人标注**：人工核对由 ai 完成，没有双人复核/仲裁；边界样本（风格、卖点）有主观性。
4. **模型版本会漂移**：`qwen3.7-plus` 是服务端别名，历史结果为 `qwen3-vl-plus`；同一提示词在不同时间可能返回不同结构，必须记录 `model + prompt version + checked_at`。
5. **RAG 是演示实现**：hash-1536 词袋没有语义能力，知识库仅 12 条 v0.1 示例，没有阈值/reranker；source 分数低且 018 泛化到所有商品。
6. **合规不是法务**：规则/LLM 都可能漏报；图片侵权、商标、平台最新规则不在覆盖内；存储分数存在过期风险。
7. **模板兜底会污染数据**：20 条 `mock=true` 含固定“冰丝”文案，若被当真实输出展示，会形成虚假宣传；本文件已排除。
8. **成本/延迟**：识别单张 p50 6.56s；合规 13 条串行总耗时 163.9 s，空响应重试会放大延迟（见 5.6）；没有做并发/限流/成本核算。

## 8. 下一步（按优先级）

**P0（比赛前必须做）**

1. 人工标注 30–50 张，覆盖至少 3 个品类、带洗标/侧背图；双人复核，建立 gold set；8 属性分别算准确率/弃权率，不再用“可判 4 字段”代替总体。
2. 修 schema：`cup` 去掉“无钢圈”，增加“不可判定”；`craft` 保留“无钢圈/果冻条/无感标签”；迁移历史标注并在前端显示“不可判定”，不要逼模型二选一。
3. 合规：把 ORIGIN 的平台必填改成 high；把 push-up/lift 规则按平台分支（ID warn，EN pass）；审核结果写入 `rules_version + checked_at`，文案变更后失效重算；前端不直接展示 stored score。

**P1（比赛后两周）**

4. 换真实 embedding（bge-m3 / text-embedding-v3）+ 最低分阈值 + reranker；知识库补到每类 20–50 条，带真实来源/链接/版本；`sources` 只展示“参考片段”，不冒充文案引用。
5. 生成后加“文案 vs 属性/图片”一致性校验：detachable/jelly/ice-silk/wireless/push-up 等断言必须有属性或图证；不满足则降级为通用文案或要求人工确认。
6. 合规 LLM 建 50–100 条法务复核集，按规则算 precision/recall；输出严重度统一（C 缺百分比至少 warn，O 跨境缺省 high）。

**P2（持续）**

7. 置信度校准/弃权：按字段设置阈值，低置信度不写入主数据；同款多图投票，减少颜色/角度导致的抖动。
8. 成本与延迟：识别并发、缓存、图片压缩；合规批量异步；记录 token/费用。

## 9. 复现与证据索引

### 9.1 复现命令（本机）

```bash
cd 布谷织译/apps/api

# 1) 测试
uv run pytest -q

# 2) 识别 12 张（真实调用，非 mock；图片在仓库 assets/test_picture/）
PYTHONPATH=. .venv/bin/python - <<'PY'
import glob, json, os
from app.services.recognition import recognize_with_qwen
out = []
for p in sorted(glob.glob("../../assets/test_picture/IMG_46*.jpeg")):
    r = recognize_with_qwen(p)
    r["sample_id"] = os.path.basename(p)
    out.append(r)
json.dump(out, open("/tmp/recognition_after.json", "w"), ensure_ascii=False, indent=1)
PY

# 3) 合规 13 条（真实 DeepSeek 调用）
PYTHONPATH=. .venv/bin/python - <<'PY'
import json
from app.models import Generation
from app.services.compliance_llm import assess_compliance
# ids 见 5.1；从 /tmp/generations.json 读取真实记录后逐条 assess_compliance
PY
```

### 9.2 证据文件

| 文件 | 内容 |
| --- | --- |
| `docs/交付文档/evidence/recognition_baseline_runs.json` | 10 张图改动前原始输出（items/confidence/evidence/usage/latency） |
| `docs/交付文档/evidence/recognition_baseline_review.csv` | 80 行长表：预测/人工/判定/备注 |
| `docs/交付文档/evidence/recognition_baseline_summary.json` | 改动前统计 |
| `docs/交付文档/evidence/recognition_runs.json` | 改动后 12 张原始输出（同 10 张 + 4657/4658；见 3.5） |
| `docs/交付文档/evidence/recognition_after_review.csv` | 改动后同 10 张的 80 行长表：预测/人工/判定/备注 |
| `docs/交付文档/evidence/recognition_summary.json` | 改动后统计（见 3.5） |
| `docs/交付文档/evidence/compliance_runs.json` | 13 条文案基线：规则/LLM 完整 checks、stored score、耗时 |
| `docs/交付文档/evidence/compliance_review.csv` | 13 条逐项人工预期与基线规则/LLM 对照 |
| `docs/交付文档/evidence/compliance_metrics.json` | 基线规则/LLM 命中/误报/漏报汇总 |
| `docs/交付文档/evidence/compliance_after_runs.json` | 改动后 13 条完整输出；`rules_version` 标明 `-llm` / `-fallback` |
| `docs/交付文档/evidence/compliance_after_review.csv` | 改动后逐项人工预期、baseline/after 级别对照 |
| `docs/交付文档/evidence/compliance_summary_after.json` | 改动后 13 条/11 条 LLM/2 条回退的命中、误报、漏报 |
| `docs/交付文档/evidence/rag_audit.json` | 24 个商品检索、456 个 source 统计、引用计数 |
| `docs/交付文档/evidence/data_coverage.json` | 数据库只读快照：24 商品/134 生成（114 真实+20 mock）/12 知识块/3 标注 |

### 9.3 关键源码位置

- 识别：`apps/api/app/services/recognition.py`（`_build_prompt` 73-83、`recognize_with_qwen` 232-293）。
- 合规规则：`apps/api/app/services/compliance.py`（`check_listing`）。
- 合规 LLM：`apps/api/app/services/compliance_llm.py`（`_prompt` 83-124、`assess_compliance` 223）。
- 检索：`apps/api/app/services/retrieval.py`（`_product_query` 24-37、`search_knowledge` 40-67）。
- 字段本体：`apps/api/app/services/annotation.py`（`ANNOTATION_FIELDS` 11-24）。
- 生成：`apps/api/app/services/content.py`、`llm.py`。

---

**一句话总结**：AI 模块已经能跑通“识别→文案→合规→RAG 记录”的真实链路，但当前证据只支持“辅助 + 人工复核”；识别错误会传播到文案，RAG 的 source 不是文案引用，合规分数还存在过期与平台误报。比赛演示应展示真实样本、失败案例和上述边界，而不是硬编码分数。
