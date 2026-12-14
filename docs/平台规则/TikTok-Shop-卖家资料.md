# TikTok Shop 后端：卖家资料、市场、原产地与价格历史（t88）

> 范围：只改后端字段、规则数据映射、合规检查与 listing 导出；不新增未经核实的平台 rule_id，不切硬闸门（t84 的 advisory 体系保留），不改前端 t89 的 manual confirmation UI。
> 规则 JSON 版本：`schema_version = 1.3.0`；运行时 `rules_version` 为 `tiktok-1.3.0`（由规则文件派生，不再用通用 `0.3.1-llm` 冒充平台版本）。

## 1. 数据模型与 API

### 1.1 新增字段（Product）

| 字段 | 类型/列 | 说明 |
| --- | --- | --- |
| `contact_name` | `String(128)` | 卖家联系人 |
| `contact_phone` | `String(64)` | 联系电话 |
| `contact_email` | `String(254)` | 联系邮箱 |
| `contact_address` | `String(500)` | 联系地址（含邮编） |
| `response_time` | `String(64)` | 回复时效 |
| `origin_country` | `String(64)` | 原产国 |
| `imported_goods` | `String(16)` | `Yes` / `No` |
| `price_history` | `JSONB`（JSON 数组） | `[{"date": "YYYY-MM-DD", "price": 299}]` |
| `market_reference_price` | `Numeric(12,2)` | 市场参考价 |
| `activity_record` | `JSONB`（JSON 对象） | 促销活动说明 |

- `ProductCreate` / `ProductOut` 增加同名字段；`imported_goods` 只接受 `Yes` / `No` / `null`，非法值 422。
- 新增 `ProductUpdate`（全部可选）与 `PATCH /api/v1/products/{product_id}`：登录且可写商品的角色可用（`require_uploader` + 商品归属校验）；`exclude_unset` 局部更新，未传字段不动。老客户端继续用原有 `PATCH /products/{id}/attribute` 等接口不受影响。
- `apps/api/migrations/003_add_seller_profile_data.sql` 提供 PostgreSQL `ADD COLUMN IF NOT EXISTS`；`app/db.py:init_db()` 同步做幂等 ALTER，旧库启动即兼容。
- 空值统一含义 **“未提供”**：数据库为 NULL，合规 skipped 原因写“未提供（可补录）”，listing 显示 `未提供`。

### 1.2 合规响应

`ComplianceOut` 新增：

- `platform_error: str | None`：平台级前置错误（当前用于 TikTok 未选市场）。
- `market_region_required: bool`：为 true 时前端应引导选择市场。
- 原有 `market_region`、`rules_version`、`rules_skipped_details`、`manual_fields` 等继续返回。

TikTok 的 `market_region` 读取 generation 快照优先、商品次之。**GLOBAL 不再当作“所有地区”使用**：

- `POST /generations/{id}/compliance` 仍返回 200 的合规报告形状，但 `platform_checks=[]`、`platform_export_allowed=false`、`export_allowed=false`、`platform_error` 明确提示“TikTok 必须选择目标市场（market_region）……”、`market_region_required=true`。
- `POST /generations/{id}/export` 命中该状态返回 **409**，detail 直接给出同一中文提示，不生成 ZIP。
- 非 TikTok（Shopee/Lazada/AI 自定义平台）仍走通用 8 条 + generic fallback，`platform_error=null`、`market_region_required=false`。
- 单条重检 `POST /generations/{id}/compliance/{rule_id}/check` 在 GLOBAL 下返回 `applicable=false`、`skipped=true` 的提示，不按某一国规则误判。

## 2. 规则映射（复用既有 rule_id，不造新 ID）

`tiktok.rules.json` 与后端副本 `apps/api/app/data/platform_rules/tiktok.rules.json` 同步更新：

| 数据/规则 | 新 data_id | 存储落点 | 缺失语义 |
| --- | --- | --- | --- |
| IP-003 标题/描述/图片文字 | `content.title/description/bullets`、`image.ocr_text` | Generation content、Product.ocr_text | skipped（可补录/人工复核按字段） |
| IP-003 卖家联系 | `store.contact_name/phone/email/address/response_time` | Product 对应列 | 缺任一项 → skipped，field_reasons=`未提供（可补录）` |
| ORIGIN-001 原产国 | `product.origin_country` | Product 列 | 缺失按规则 `hit`（原产国未填本身） |
| ORIGIN-002 进口商 | `product.origin_country`、`product.imported_goods` | Product 列 | skipped（可补录）；不从 origin 自动推导 imported_goods |
| PROMO-002 价格 | `pricing.currency/list_price/sale_price/shipping_fee/tax`、`pricing.market_reference` | Product.currency/price/sale_price/shipping_fee/tax/market_reference_price | 无促销宣称按 empty 语义 pass；有促销宣称缺值 → skipped（可补录） |
| PROMO-003 历史价/活动 | `pricing.historical_price`、`pricing.activity_record` | Product.price_history / activity_record JSON | 同上；有值后规则真正参与判定（可能 pass 也可能命中，取决于文案） |

实现要点（`app/services/platform_rules.py`）：

- `_data_status` 对 `product.*` 直读 Product 列；旧 `product.attributes.*` 路径仍兼容（origin_country/imported_goods 列空时回退 attributes）。
- `store.contact_links` 兼容路径保留，但 IP-003 的 `requires_data` 已不再引用 `store.name` / `store.contact_links`，改由 5 个卖家联系字段驱动。
- `_SUPPLEMENTABLE_DATA_IDS`：原产地、进口商、5 个联系字段、3 个价格历史/参考/活动字段。缺失时：
  - `rules_skipped_details[*].reason` 仍为 `missing_data`；
  - `field_reasons[field]` 为 `未提供（可补录）`；
  - 不放进 `manual_fields`；仍按 t84 规则阻断导出（因为是“可补但还没补”，不是仅需人工确认）。
- 规则 `store.name` 数据项保留在 `data_requirements` 中但不再被 IP-003 引用；`image.ocr_text` 有 Product.ocr_text 或 content.ocr_text 时参与规则，否则仍 manual。
- 未新增 IP-003 之外的 contact rule_id、也没有伪造官方 contact 规则；PROMO/ORIGIN 均复用原 ID。

## 3. 导出 listing 中的卖家资料

`app/services/export.py` 只在 `listing.md` / `listing.txt` 追加，不写入 title/description/bullets/keywords 等对外文案字段：

- `## Seller contact`：Contact person / Email / Phone / Address / Response time
- `## Origin & pricing`：Origin country / Imported goods / Price / Sale price / Shipping fee / Tax / Currency / Market reference price / Price history / Activity record

空字段（`None`）在文档中显示 `未提供`，JSON 字段空值显示 `未提供`。这些字段来自 `Product`，不来自生成文案，避免模型改动或泄露到商品文案中。

## 4. 改动文件

- `apps/api/app/models.py`：Product 新列
- `apps/api/app/schemas.py`：ProductCreate/ProductOut/ProductUpdate/ComplianceOut
- `apps/api/app/db.py`：幂等 ALTER
- `apps/api/migrations/003_add_seller_profile_data.sql`：迁移 SQL
- `apps/api/app/routes.py`：创建赋值、`PATCH /api/v1/products/{id}`、GLOBAL 导出 409
- `apps/api/app/services/platform_rules.py`：数据读取、GLOBAL 闸门、可补录语义
- `apps/api/app/services/export.py`：listing 卖家/原产地/价格段落
- `docs/平台规则/tiktok.rules.json`、`apps/api/app/data/platform_rules/tiktok.rules.json`：schema 1.3.0、data_id/requires_data 更新
- `apps/api/tests/test_platform_rules.py`、`apps/api/tests/test_api_integration.py`：t88 单测/集成测试

## 5. 验证

```bash
cd apps/api
uv run pytest -q
# 211 passed, 2 warnings in 30.15s

uv run pytest -q tests/test_platform_rules.py
# 23 passed
```

测试覆盖：

- 原产地/进口商读 Product 列，缺失字段进 skipped 且中文原因“未提供（可补录）”；
- IP-003 在 5 个联系字段齐全时真正执行（pass/hit），缺失时 skipped 且非 manual；
- PROMO-002/003 在价格历史/参考价/活动有值后进入 rules_applied；
- GLOBAL 地区：合规返回 `platform_error` / `market_region_required` / `export_allowed=false`，导出 409；
- 创建 + PATCH 卖家资料字段往返（未提交字段保持）；
- ZIP 的 `listing.md` / `listing.txt` 含联系人/邮箱/回复时效/原产地/价格历史/活动，空税费用“未提供”；
- 既有 185+ 规则与 207 基线全量回归：211 passed。

## 6. 给 t89 前端的接口契约（不越界改 UI）

- 可写接口：`PATCH /api/v1/products/{product_id}`，请求体可只带要改的字段：
  `contact_name, contact_phone, contact_email, contact_address, response_time, origin_country, imported_goods ("Yes"|"No"), price, sale_price, shipping_fee, tax, currency, market_reference_price, price_history, activity_record`。
- 创建接口 `POST /api/v1/products` 接受同名字段；响应 `ProductOut` 回读。
- TikTok 商品必须先选 `market_region`（ID/TH/MY/VN/PH/US）；未选时合规报告带 `platform_error`、`market_region_required=true`，导出 409。
- 合规报告 `rules_skipped_details` 中 `field_reasons` 会区分 `人工未提供`（manual）与 `未提供（可补录）`（supplementable）。

## 7. 说明与限制

- 本次未切硬闸门、未改前端确认 UI。平台层仍 advisory + t84 导出闸门；数据缺失不会伪造 pass。
- `store.name` 数据项目前无规则引用，保留用于后续店铺规则，不影响当前判定。
- 规则版本升级只体现在 `schema_version`/`rules_version`；未新造官方规则来源。
- 真实卖家联系方式由卖家在商品资料中录入；后端不会自动抓取或编造。
