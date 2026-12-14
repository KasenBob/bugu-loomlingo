# TikTok Shop 卖家资料、人工确认与 COMPOSITION-003 全链路验收（t91）

- 日期：2026-12-14
- 验收对象：t88（市场/卖家资料/原产地/价格历史）、t89（人工复核确认 + COMPOSITION-003）、t90（前端接入）
- 环境：API `http://127.0.0.1:8000`、Web `http://127.0.0.1:3000`（standalone 最新 build），登录管理员 `ops_e2e`；验收基于当前工作区（未 commit）代码。
- 结论：**不通过**。其余链路通过，但 **COMPOSITION-003 在真实商品属性上存在 P1 误判**：多材质未分层时被属性证据里的“面料”二字误判为已分层，返回 `pass` 而非 `warn`。修复后可复验。

---

## 1. 验收矩阵

| # | 验收项 | 结果 | 说明 |
| --- | --- | --- | --- |
| 1 | 市场：未选市场 TikTok 409/提示；ID/TH 规则版本与适用规则按市场；页面显示市场/版本 | 通过 | GLOBAL 合规返回 `platform_error/market_region_required`，导出 409；UI 有“待选市场/必须选择目标市场”提示；TH/ID 均为 `tiktok-1.4.0-2026-12-14`，适用规则数 TH 14、ID 22；T78 页面显示 `泰国 TH · tiktok-1.4.0-2026-12-14` |
| 2 | 卖家资料 8 字段可填可存可编辑；合规 map 从 skipped 变为 pass/可补；邮箱进 listing/导出 | 通过 | T78 保存联系人/电话/邮箱/地址/响应时效/原产国/进口商品；PATCH 响应时效 12 小时内→24 小时内往返；非法 `imported_goods` 返回 422；价格/促销字段保存后 listing 与导出含价格历史/市场参考价/活动记录/邮箱；T78 的 IP-003 由 skipped 转为 pass |
| 3 | 人工确认：未确认 409；逐项确认后 200 + warning/manifest；blocking 仍 409；刷新保留 | 通过 | T78 5 条 manual-only：清空确认→导出 409 列出 5 条 rule_id/字段；尝试确认 blocking `TIKTOK-COMPOSITION-002` 返回 409；逐条 POST 5 条后 GET=5、导出 200、响应头与 manifest 正确；UI 显示已确认 5 条、可导出；刷新后仍保留 |
| 4 | COMPOSITION-003：单材质 pass；多材质未分层 warn；分层/主次 pass；提示可执行 | **不通过（P1）** | 单材质 pass、分层/主次 pass 正常（合成数据）；但真实 T78 生成记录在 `market_region=US`、`content.fabric="100% cotton with polyester trim"` 时返回 **pass**，原因是 T78 的 `attributes.style.evidence="网眼面料与功能性结构"` 含“面料”，被 `_composition_layers` 当成已分层关键词 |
| 5 | 回归：三品类、Shopee/Lazada、通用 8 条、长图/导出、20 张上限；pytest 207+、lint/tsc/build/diff | 通过 | `pytest` 218 passed；ruff/lint/tsc/build/diff 均 0；Shopee 合规返回 `platform=shopee, score=100, export_allowed=true, rules_version=generic-0.3.1-llm, platform_checks=[]`；T78 长图 1200×906；20 张上限由 `test_image_set_generate_enforces_twenty_image_capacity` 等覆盖 |
| 6 | 报告 + 截图 | 通过 | 本报告；截图见第 5 节 |

---

## 2. 关键验证证据

### 2.1 市场强制与市场版本

- 产品：`P0 文胸 E2E`（`d38a270f-d4ca-4476-99a3-be278ca8a085`，`market_region=GLOBAL`，generation `7ba64ba6-e98e-43b1-bf18-f0af43fa5441`）。
- `POST /generations/{id}/compliance` 返回 200：
  - `score=100`
  - `export_allowed=false`
  - `platform_error="TikTok 必须选择目标市场（market_region）后再检查，GLOBAL 仅表示待选，不能作为市场使用。"`
  - `market_region_required=true`，`platform=tiktok`，`rules_version=tiktok-1.4.0-2026-12-14`
- `POST /generations/{id}/export` 返回 **409**，detail 为同一中文提示。
- UI 第 4 步显示“待选市场”、平台规则未通过原因与“导出将被 409 拒绝”：`docs/交付文档/screenshots/tiktok-data/t91-01-bra-market-error.png`。
- TH T78：`rules_version=tiktok-1.4.0-2026-12-14`，适用检查 14 条，平台 100；页面显示“泰国 TH · 规则版本 tiktok-1.4.0-2026-12-14”（`t91-02-t78-confirmed.png`）。
- 克隆同一 T78 生成记录、仅切换 `market_region=ID` 直接评估：`rules_version=tiktok-1.4.0-2026-12-14`，适用 22 条；IP-003 在 TH/ID 均为 pass。市场适用规则按 matrices 生效，版本一致。

### 2.2 卖家资料与 listing

T78 当前保存值（API 回读）：

```
contact_name=Bugu Seller
contact_phone=+86 13800000000
contact_email=seller@example.com
contact_address=Puning, Guangdong, China
response_time=24 小时内
origin_country=China
imported_goods=No
price_history=None（验收临时写入后已恢复）
market_reference_price=None（同上）
activity_record=None（同上）
```

- `PATCH /products/{id}` 修改 `response_time` 为“12 小时内”，回读成功；再改回“24 小时内”成功。
- 非法 `imported_goods="Maybe"` 返回 **422**。
- 临时写入 `price=199, sale_price=179, shipping_fee=0, tax=0, currency=THB, market_reference_price=299, price_history=[{"date":"2026-12-01","price":299}], activity_record={"activity":"12.12","price":249}` 后：
  - 产品 API 回读全部字段；
  - 导出 `listing.md` 包含 `## Seller contact`、`seller@example.com`、`Market reference price: 299.00`、`Price history`、`Activity record`；
  - 随后恢复原值（`price=590, sale_price=490, shipping_fee=0, tax=35, currency=THB`，其余 `None`）。
- T78 平台评估中 `TIKTOK-IP-003` 由缺少联系字段的 skipped 变为 **pass**；`manual_review_rule_ids` 从含店铺/联系方式类缩减为 5 条（IMAGE-005..008、IP-001）。

### 2.3 人工复核闸门

T78 generation `cd4f1d43-1419-4e3b-adc8-c136af8e7929`：

1. 清空该 generation 的人工确认记录后，GET `manual-reviews` 数量 0。
2. 导出 → **409**：
   `TikTok 人工复核项未全部确认，禁止导出：TIKTOK-IMAGE-005（字段：image.visual_analysis）；...；TIKTOK-IP-001（字段：image.visual_analysis）`
3. 尝试 POST 确认 blocking 规则 `TIKTOK-COMPOSITION-002` → **409**：
   `规则 TIKTOK-COMPOSITION-002 不是可人工确认的 manual-only 项，不能绕过自动检查`
4. 逐条 POST 确认 5 条（默认 fields、备注“QA 人工核对（t91）”）→ 均 200；GET 返回 5 条，`confirmed_by=运维E2E`，`fields=[image.visual_analysis]`。
5. 导出 → **200**，响应头 `X-Compliance-Warning: manual-review-required`、`X-Manual-Review-Confirmed: true`；manifest：
   - `manual_review_required=true`
   - `manual_review_confirmed=true`
   - `manual_review_pending_rule_ids=[]`
   - `manual_review_rule_ids=[TIKTOK-IMAGE-005..008, TIKTOK-IP-001]`
   - `manual_reviews` 5 条
6. UI 第 4 步显示“人工复核已确认（5 条）/人工复核确认均已通过/可导出并附带 warning”，确认人/时间/字段保留并刷新后仍显示：`docs/交付文档/screenshots/tiktok-data/t91-02-t78-confirmed.png`。

### 2.4 COMPOSITION-003（P1 失败项）

单元测试覆盖（全部通过）：

- `test_composition_003_single_material_does_not_false_positive`：`100% cotton` → pass
- `test_composition_003_multi_material_unlayered_warns`：`cotton and polyester`（构造 attributes 无“面料”词）→ warn
- `test_composition_003_layered_or_primary_secondary_passes`：`Shell/Lining`、`Primary/Secondary`、`95% cotton, 5% elastane` → pass
- `test_composition_003_attributes_layer_labels_count`：attributes 中“面料：棉；里料：涤纶” → pass
- `test_composition_003_missing_fabric_is_skipped_not_pass`：fabric 空 → skipped

**真实验收失败复现**（T78，US，不改数据库）：

```text
product = T78地区数据源-泰国 (ccacffc2-e55c-451d-9a45-08fc1074e532)
generation.content.fabric = "100% cotton with polyester trim"
generation.market_region = "US"
product.attributes.style.evidence = "网眼面料与功能性结构"
→ TIKTOK-COMPOSITION-003 = pass
  message = 符合 TikTok 平台规则：多材质服装须按主/次成分或面料/里料/填充分层标注
```

原因与代码位置：

- `apps/api/app/services/platform_rules.py:768-769`：`_composition_layers` 将 `fabric` 与 `_flatten_composition_strings(product.attributes)` 拼接成 `text`。
- `apps/api/app/services/platform_rules.py:736-752`：`_flatten_composition_strings` 递归收集 attributes 内**所有字符串**（含 `style.evidence`），只跳过 `confidence/score/bbox/coordinates`。
- `apps/api/app/services/platform_rules.py:772-777`：`layer_keywords` 含“面料”，`"面料" in text` 命中 `style.evidence` 的“网眼面料…”→ 直接返回 pass，未进入多材质 warn 分支。
- 因此任何商品属性说明中出现“面料/表层/填充/里料”等词（识别 evidence 很常见）都会让 COMPOSITION-003 的多材质 warn 失效。这是验收项 4 的直接失败，且 t90 报告里的多材质 UI 截图只在特定临时属性状态成立，当前恢复后的 T78 真实数据即复现 false pass。

建议修复（不在本次 QA 改动范围）：

1. 组成分层检测只读取真正的成分字段（如 `content.fabric`、attributes 的 `fabric/material/composition` 等），不要把 `style.evidence`、卖点、尺码等文本拼进 `text`。
2. 增加回归测试：product.attributes 的 evidence/style 含“面料/里料”，但 fabric 为多材质并列时仍应 warn。
3. UI 第 5 步的 COMPOSITION-003 提示块只有 warn 时显示；修复后需补一条真实 T78/US 的多材质截图。

### 2.5 回归与静态检查

| 命令 | 结果 |
| --- | --- |
| `cd apps/api && uv run pytest -q` | **218 passed, 2 warnings in 31.73s** |
| `cd apps/api && uv run ruff check --select F401,F821,F841,E9 .` | 通过（0） |
| `cd apps/web && pnpm lint` | 通过（exit 0） |
| `cd apps/web && pnpm exec tsc --noEmit` | 通过（exit 0） |
| `cd apps/web && pnpm build` | 通过（exit 0，20 路由） |
| `git diff --check` | 通过（exit 0） |

补充：

- Shopee（4743 旧 generation `98206ffd-bc7c-4c85-bed3-b881b4c2c046`）合规返回：`platform=shopee, score=100, export_allowed=true, rules_version=generic-0.3.1-llm, platform_checks=[], manual_review_required=false`；没有出现 TikTok 规则/人工确认字段。该旧 generation 非 active，导出被文案确认前置校验 409，属于预期前置条件，不是平台闸门。
- T78 长图生成成功：`/products/{id}/long-image.png` 200，1200×906。
- 20 张上限、三品类流程、套图/长图/导出由 218 个 pytest 用例覆盖（`test_image_set_generate_enforces_twenty_image_capacity` 等）。
- 本次验收未修改业务代码；仅写入/恢复测试商品数据与文档/截图。

---

## 3. 其他观察（非阻塞）

| 级别 | 位置 | 问题 |
| --- | --- | --- |
| P3 | T78 第 2 步截图 `t91-03-seller-profile.png` | 页面显示“11 个属性”，但底部提示仍写“8 个属性已锁定/8 个属性已确认”，为历史文案残留；不影响保存与后续流程 |
| P3 | t90 报告/截图 10 | 多材质提示截图基于临时属性；当前真实 T78 恢复 `style.evidence` 后该场景返回 pass（与 2.4 同一 P1，不重复计） |

---

## 4. 测试数据状态

- T78：`market_region=TH`，人工复核重新确认 5 条（确认人运维E2E、备注“QA 人工核对（t91）”，时间 2026-12-14 22:58 前后）；卖家资料保留（Bugu Seller/…/China/No）；`response_time` 恢复“24 小时内”；价格/价格历史/市场参考价/活动记录恢复至验收前值；`content.fabric` 未改动（92% Polyester / 8% Spandex）。
- `P0 文胸 E2E`：未改数据；GLOBAL 合规结果已重新计算（100/平台错误）。
- 4743/4744/4733：未改数据。
- 临时生成记录仅存在于内存事务并回滚，未落库。

---

## 5. 截图

| 文件 | 说明 |
| --- | --- |
| `docs/交付文档/screenshots/tiktok-data/t91-01-bra-market-error.png` | GLOBAL 未选市场：通用 100 但平台规则错误、导出 409 提示 |
| `docs/交付文档/screenshots/tiktok-data/t91-02-t78-confirmed.png` | T78 TH：5 条人工复核全部确认、可导出 warning、市场/版本显示 |
| `docs/交付文档/screenshots/tiktok-data/t91-03-seller-profile.png` | T78 第 2 步卖家资料卡：8 字段可编辑保存、原产国/进口商品 |
| `docs/交付文档/screenshots/tiktok-data/01..10-*.png` | t90 的前端接入截图（新建页资料、待确认/已确认、第5步引用、第6步导出 warning、多材质提示） |

---

## 6. 结论

**不通过（仅 COMPOSITION-003 一项 P1）**：

- 市场强制、卖家资料 8 字段读写与 listing、人工确认 409→200/blocking 409/manifest、回归与构建均通过。
- COMPOSITION-003 对“多材质未分层”在真实 T78 属性上返回 `pass`（`platform_rules.py:768-777` 将 `style.evidence` 的“面料”当成层次关键词），验收项 4 未满足；需修复后复验。

---

## 7. t92 修复复验记录（2026-12-14）

- 复验版本：提交 `06fed0d`（工作区干净，`git status` 无未提交业务改动）。
- 修复内容：
  - `apps/api/app/services/platform_rules.py:763-778` 新增 `_composition_attr_strings`，只读取 `fabric / material / composition / shell / lining / filling / padding / trim` 成分相关字段（递归 `items` / `attributes`），不再把 `style.evidence`、卖点、尺码等文本拼入成分判断。
  - `platform_rules.py:780-793` 的 `_composition_layers` 改用该函数。
  - 新增 `tests/test_platform_rules.py::test_composition_003_ignores_non_composition_evidence`：`style.evidence="网眼面料与功能性结构"` 时多材质仍应 warn。

### 7.1 真实 T78 复现结果

在 T78 真实 generation（`cd4f1d43-1419-4e3b-adc8-c136af8e7929`，`style.evidence="网眼面料与功能性结构"`）上临时将 `market_region=US`、`content.fabric="100% cotton with polyester trim"`，并调用合规检查：

```text
TIKTOK-COMPOSITION-003 = warn
检测到多种材质（cotton、polyester）并列，但未按主/次成分或面料/里料/填充分层标注。
建议：请按“面料/里料/填充”逐层标注，或至少写明主成分/次成分及占比，例如“面料：95% 棉、5% 氨纶；里料：100% 涤纶”。
```

- UI 第 4 步显示“多材质提示（TIKTOK-COMPOSITION-003 · 需修改）”、命中详情与可执行建议，平台导出 409：`docs/交付文档/screenshots/tiktok-data/t92-01-composition-warn.png`。
- 该临时画面同时命中 `TIKTOK-ORIGIN-001`（T78 历史 `attributes.origin_country=Thailand` 与 `Product.origin_country=China` 冲突），属于原产物料冲突，不是本次 COMPOSITION-003 修复引入；不影响成分规则证据。
- 复验后已恢复 T78：`market_region=TH`、generation snapshot 回退（原为 `None`）、`content.fabric="92% Polyester / 8% Spandex"`，重新 confirm + compliance → `score=100, platform_score=100, export_allowed=true`，人工确认 5 条仍在，export 200（`X-Compliance-Warning: manual-review-required`）：`docs/交付文档/screenshots/tiktok-data/t92-02-t78-restored.png`。

### 7.2 单元/场景回归

- 官方测试：`uv run pytest -q tests/test_platform_rules.py` → **29 passed**（含新增 evidence 回归用例）。
- 合成场景：单材质（构造 attributes 与 fabric 一致）→ pass；分层 `Shell/Lining` → pass；主/次 `Primary/Secondary` → pass；比例 `95% cotton, 5% elastane` → pass；缺 fabric → `skipped`（非 pass）。
- 说明：在 T78 上仅把 `content.fabric` 改成 `100% cotton` 而保留其历史 `attributes.material=Polyester` 时仍会 warn，这是成分数据本身冲突（cotton + polyester），不是单材质误报；干净单材质由官方单测覆盖。
- 全量：`cd apps/api && uv run pytest -q` → **219 passed, 2 warnings in 34.62s**；`ruff` 0；`pnpm lint` 0；`tsc --noEmit` 0；`pnpm build` 0；`git diff --check` 0。
- 其他回归抽查：P0 文胸 GLOBAL 导出仍 409（必须选择市场）；T78 TH 卖家邮箱 `seller@example.com` 仍在、人工确认 5 条仍在、导出 200；三品类/20 张上限/Shopee fallback 由 219 个测试覆盖。

### 7.3 t92 结论

**通过（P1 已关闭）**：COMPOSITION-003 在多材质未分层 + `style.evidence` 含“面料”的真实 T78 数据上正确返回 warn 并给可执行建议；单材质/分层/主次/缺 fabric 测试全部通过；市场、卖家资料、人工确认与回归均无退化。
