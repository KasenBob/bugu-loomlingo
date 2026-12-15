# TikTok Shop 平台规则后端接入

> 任务：t70。范围：后端合规检查、响应契约、测试与报告；不做 Shopee/Lazada 官方规则，不改前端。
>
> 规则来源：`docs/平台规则/tiktok.rules.json`（当前 t118：27 条生效 8 类规则 + 1 条退役规则 + 3 条补充检查；schema 1.4.0，含 44 个 `data_requirements`、`regions_applicable`、`requires_data`、`missing_data_semantics`；下文为 t70 原始接入记录）。

## 1. 结论

- 合规检查已能按 `generation.platform` 加载 TikTok 规则：TikTok 返回独立的 `platform_checks`、`platform_score`、`rules_version`、`rule_sources`、`rules_applied`。
- 通用 8 条规则仍走原有 `compliance.py` / `compliance_llm.py`，`checks` 数量和内容不变；平台层是**附加报告**，不改变 `score` / `export_allowed`，避免 177 条已有测试与历史导出语义回归。
- 非 TikTok 平台明确 `platform_fallback=true`，`rules_version` 为 `generic-*`，不会冒充 TikTok 官方规则；Shopee/Lazada 暂不提供官方规则。
- 单条重检支持 `TIKTOK-*`；规则存在但缺少图片宽高/价格/证书等上下文时，返回“需人工复核”的 pass 说明，而不是 404。
- 全量测试：**183 passed**（含本任务新增 6 个测试）。

## 2. 平台规则加载

### 2.1 文件位置与优先级

`app/services/platform_rules.py` 按以下顺序只读加载：

1. `docs/平台规则/tiktok.rules.json`（仓库根，规则表主副本）；
2. `apps/api/app/data/platform_rules/tiktok.rules.json`（部署副本，已同步）。

JSON 读不到或解析失败时，TikTok 也返回 `platform_fallback=true`、空 `platform_checks`，并在 `rules_version` 使用 generic 前缀；不会把网络/文件错误抛成 500。

### 2.2 版本号

- TikTok：`tiktok-<schema_version>-<last_verified>`，当前为 `tiktok-1.0.0-2026-12-14`。
- 非 TikTok / 文件缺失：`generic-<engine_version>`；如果通用引擎本身是回退结果，则为 `generic-0.3.1-llm-fallback`。
- `engine_version` 单独保留通用引擎版本，不再用 `0.3.1-llm` 冒充平台规则版本。

## 3. API 契约

### 3.1 `ComplianceOut` 新增字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `platform` | string | 本次实际使用的平台（如 `tiktok` / `shopee`） |
| `engine_version` | string \| null | 通用 8 条引擎版本，便于区分平台层与通用层 |
| `platform_fallback` | bool | true 表示没有对应平台官方规则，使用 generic fallback |
| `rule_sources` | array | 去重后的来源清单：`source_url/source_title/effective_date/confidence/platform/rule_ids` |
| `rules_applied` | string[] | 本轮实际判定的平台规则 id（含 pass） |
| `rules_skipped` | string[] | 因缺数据未判定的规则 id |
| `platform_checks` | array | TikTok 平台检查项，字段见下 |
| `platform_score` | int \| null | 平台层独立分（100 - warn*6 - high*15） |
| `platform_export_allowed` | bool \| null | 仅平台层是否全部 pass；**不改变**通用 `export_allowed` |

`checks` 仍是通用 8 条，保持原 6 字段形状（`rule_id/category/level/message/suggestion/location`），不因平台接入多出 null 字段。

### 3.2 `platform_checks` 单项

```json
{
  "rule_id": "TIKTOK-ABSOLUTE-001",
  "category": "绝对化用语",
  "level": "high",
  "message": "禁止 No.1/最佳/第一/唯一/100% 天然等绝对化与最高级宣称...",
  "suggestion": "删除绝对化表述，改为可证明的描述...",
  "location": "title,description",
  "platform": "tiktok",
  "source_url": "https://seller-...",
  "source_title": "Product Listing Policy...",
  "effective_date": "2026-12-13",
  "confidence": "official"
}
```

`level` 只使用既有 `pass|warn|high`；平台规则命中时使用规则自身 level，通过时为 `pass`。

### 3.3 单条重检

`POST /api/v1/generations/{id}/compliance/{rule_id}` 现在同时接受：

- 通用 8 条 id（原有行为不变）；
- `TIKTOK-*` 平台规则 id。

平台单条返回 `PlatformComplianceCheck`（包含来源字段）；未知 id 仍 404。

`POST /compliance/commit` 传 `TIKTOK-*` 时不会把平台项混入通用 8 条计分，而是整篇重算并返回完整平台报告；`generation.compliance_checks` 仍只存通用 checks。

## 4. 判定策略

### 4.1 已实现自动判定

| 类型 | 规则示例 | 判定方式 |
| --- | --- | --- |
| `composition_format` | TIKTOK-COMPOSITION-001/002 | 纤维名称、百分比合计 95–105；纯棉/纯毛等材质宣称与成分表交叉核对 |
| `required_field` | TIKTOK-SIZE-001 | 尺码表存在、单位可识别 |
| `required_measurements` | TIKTOK-SIZE-002 | 女裤/男裤 waist+hip；文胸 underbust+bust |
| `size_chart_coverage` | TIKTOK-SIZE-003 | 覆盖尺码、禁止模板化模糊表述（当前检查可验证部分） |
| `attribute_consistency` | TIKTOK-ORIGIN-001 | 原产国属性非空、与描述/属性不矛盾 |
| `image_count` | TIKTOK-IMAGE-003 | 图片数量 ≤9、有主图；有宽高时检查方图 |
| `claim_requires_evidence` | TIKTOK-CLAIM-EFFICACY-002 | 性能/天然/有机宣称需证书或检测报告 |
| `unverifiable_credential_claim` | TIKTOK-CLAIM-EFFICACY-003 | “获奖/认证/第一”等需授权或证明 |
| `regex` / `length` / `word_count` | ABSOLUTE/PROMO/TITLE/DESC | 绝对化、促销、站外联系、标题长度、描述词数 |
| `ip_infringement` | TIKTOK-IP-001/003 | 假货词与联系方式/站外链接等禁用词 |
| `material_claim_consistency` | TIKTOK-COMPOSITION-002 | “100% cotton/cashmere”与成分表互证 |
| `attribute_equals` | TIKTOK-ORIGIN-003 | 进口商品属性与产地一致性 |

### 4.2 明确跳过的规则

当前请求上下文没有图片像素、视频文件、价格、证书原件，以下规则返回 `rules_skipped`，**不伪造 pass**：

- `TIKTOK-COMPOSITION-003`（多材质分层）
- `TIKTOK-ORIGIN-002`（进口商/多国生产信息）
- `TIKTOK-IMAGE-001/002/004–008`（首图/像素/水印/拼接/场景图等视觉规则）
- `TIKTOK-PROMO-002`（价格与促销真实性）
- `TIKTOK-IP-002`（品牌授权）

规则表里保留这些规则和来源；等接入图片尺寸、视频、价格、证书数据后再补判定，避免“没有数据就 pass”的假合规。

## 5. 真实样例

用真实男裤 `IMG_4743` 的 TikTok generation 跑 `assess_compliance`：

- 通用 8 条：`score=100`，`checks=8`，`export_allowed=True`；
- 平台层：`platform=tiktok`、`rules_version=tiktok-1.0.0-2026-12-14`、`platform_checks=18`、`platform_score=79`；
- 命中：`TIKTOK-ORIGIN-001=high`（该商品没有原产国属性）、`TIKTOK-IMAGE-003=warn`（已累积 12 张套图/模特图，超过 9 张上限）；
- 其余平台规则 pass；12 条因缺图片/视频/价格/证书数据进入 `rules_skipped`。
- 说明：平台 79 分与通用 100 分**并列展示**，不改变导出闸门；这是本次“先接入、不回归”的明确取舍。

## 6. 兼容性设计

1. **不替换**通用 8 条：`checks` 仍由原规则/LLM 轨产生，`score`、`counts`、`export_allowed` 完全沿用。
2. **不改单条通用重检**：`assess_single` 对通用 id 走原路径；平台 id 才走平台判定。
3. **不改导出**：`export_generation` 仍按通用 `compliance_score=100` 放行；平台层 `platform_export_allowed` 作为附加提示。若后续产品要求“平台规则也卡导出”，需要单独评审，不在本任务范围。
4. **不改前端**：新字段都是附加字段，老前端忽略即可。

## 7. 测试

新增：

- `tests/test_platform_rules.py`：来源/版本、TikTok 绝对化命中、Shopee fallback、平台单条重查。
- `tests/test_api_integration.py::test_compliance_response_carries_tiktok_platform_metadata`：TikTok 响应字段、通用 8 条形状、Shopee fallback。
- `tests/test_api_integration.py::test_platform_single_rule_recheck`：`TIKTOK-*` 单条 200 与来源字段。

验证命令：

```bash
cd apps/api
uv run pytest -q
# 183 passed, 2 warnings in 25.50s
```

## 8. 文件清单

- `apps/api/app/services/platform_rules.py`：规则加载、条件判定、平台报告/单条判定/附加字段。
- `apps/api/app/services/compliance_llm.py`：在 `_finish` 和 fallback 路径附加平台层；单条支持平台 id。
- `apps/api/app/schemas.py`：`PlatformComplianceCheck`、`ComplianceOut` 平台字段。
- `apps/api/app/routes.py`：单条重检允许 `TIKTOK-*`；平台规则不混入通用计分。
- `apps/api/app/data/platform_rules/tiktok.rules.json`：部署副本。
- `apps/api/tests/test_platform_rules.py`、`apps/api/tests/test_api_integration.py`。
- 本报告。

## 9. 已知限制 / 后续

1. 平台层目前是**附加合规报告**，不改变导出主闸门；若业务要求 TikTok 违规也阻止导出，需要单独决策。
2. 图片视觉/视频/价格/证书规则只做“保留 + skipped”，没有 OCR/尺寸/视频探测；不能宣称已完全覆盖 27 条生效规则；新增数据字段与 skipped 语义见 `TikTok-Shop-地区与数据源契约.md`。
3. 规则表带地区差异（US/SEA/TH 等），当前没有 `region` 入参，统一按 `regions_applicable` 全量展示；后续应按店铺地区过滤。
4. `platform_score` 是与通用分并列的独立分，不是官方 TikTok 处罚分，仅用于内部排序/提示。

## 10. t73 修复记录

### P1：通用 COMPOSITION=high 早退丢平台字段

`compliance_llm._normalize()` 在本地规则轨 `COMPOSITION=high` 时会提前返回本地报告。t72 的这个分支只设置了 `rules_version`，没有经过 `attach_platform_fields`，导致 TikTok 响应缺少 `platform`、`platform_checks`、`rule_sources` 等字段。

修复：早退分支改为 `return attach_platform_fields(generation, local_report)`，平台层与通用层始终一起返回。新增测试 `test_composition_high_still_attaches_platform_fields`：清空 `content.fabric` 构造成分缺失，断言通用 `COMPOSITION=high`，同时 `platform=tiktok`、`platform_checks` 非空、`rules_version=tiktok-1.0.0-2026-12-14`。

### P2：标题最大长度规则

在 `docs/平台规则/tiktok.rules.json` 的 `supplemental_checks` 中新增：

- `TIKTOK-TITLE-FORMAT-002`，`condition={type:"length", field:"title", max:255}`，`level=warn`；
- 来源：TikTok Shop Partner Center 商品标题字段文档
  `https://partner.tiktokshop.com/docv2/page/diagnose-and-optimize-product-202411`；
- 来源注明：US/UK/DE/ES/FR/IE/IT/JP 为 `[1,255]`，其他地区为 `[25,255]`；本规则取全局上限 255，最小 25 继续由 `TIKTOK-TITLE-FORMAT-001` 负责；
- `source_title`、`source_quote`、`effective_date`、`last_verified`、`region`、`regions_applicable`、`confidence=official`、`region_note` 齐全；
- 来源清单新增 `S17`，为上述 Partner Center 官方页面，未新增 t69 之外的虚构来源。

`platform_rules.py` 的 `length` 条件从只支持 `min` 扩展为同时支持 `max`：`len > max` 返回命中（warn），建议缩短标题。新增测试 `test_title_max_length_rule_boundaries`：255 字符 pass，300 字符命中并返回缩短建议。

### 验证

```bash
cd apps/api
uv run pytest -q
# 185 passed, 2 warnings in 25.43s

uv run ruff check app/services/platform_rules.py app/services/compliance_llm.py tests/test_platform_rules.py
git diff --check
```
