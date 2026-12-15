# TikTok Shop 地区参数化与 skipped 数据源后端接入（t76）

> 范围：只做地区过滤、数据源落库与 skipped 解释；平台层仍是 advisory，**不切导出硬闸门**（留给 t79）。
> 规则源：`docs/平台规则/tiktok.rules.json`（当前 t118 为 schema 1.4.0，27 条 active + 3 条 supplementary + 1 条 retired，含 `regions_applicable` / 44 个 `data_requirements` / `requires_data` / `missing_data_semantics` / `empty_data_semantics`）。
> 版本：`rules_version = tiktok-1.4.0-2026-12-14`（由规则文件 `schema_version + last_verified` 生成；下文为 t76 原始接入记录，t118 已补视频 missing 语义与 ORIGIN-003 证书校验）。

## 1. 数据模型与迁移

新增字段（`apps/api/app/models.py`，`init_db()` 幂等 ALTER + `apps/api/migrations/002_add_region_and_media_data.sql`）：

| 表 | 字段 | 用途 |
|---|---|---|
| `products` | `market_region`（默认 `GLOBAL`） | 目标市场 ID/TH/MY/VN/PH/US；旧数据兼容为 GLOBAL/待选 |
| `products` | `brand` / `brand_authorized` / `brand_authorization_document` | 品牌名、是否已授权、授权文件 |
| `products` | `price` / `sale_price` / `shipping_fee` / `tax` / `currency` | 价格类规则的过渡字段 |
| `products` | `certifications`、`ocr_text`、`visual_analysis` | 认证、OCR 文本、图片视觉分析结果（暂存在商品上，后续可迁子表） |
| `product_images` | `width_px` / `height_px` | 真实像素宽高（上传与生成时用 Pillow 读取并落库）；ORM 另暴露 `width`/`height` 别名 |
| `product_images` | `video_meta` | 可选视频元数据 JSONB；`content.videos` 仍作为显式视频列表入口 |
| `generations` | `market_region` | 生成时的目标市场快照；为空回退商品，再回退 GLOBAL |

- `ProductCreate` / `ProductOut` 接受并返回上述字段；`ProductImageOut` 返回宽高与 `video_meta`。
- 旧数据迁移：`ALTER TABLE ... ADD COLUMN IF NOT EXISTS`；旧图片行宽高为 NULL，会按 **missing** 进 `rules_skipped`，不会伪装通过；重新上传/生成后补齐。
- 上传图、套图生成图、AI 模特/编辑图三条 `ProductImage` 写入路径均写入实际宽高。

## 2. 地区过滤语义

- `GLOBAL`/未选市场：不过滤地区，按全量规则跑（兼容 t70 旧数据与旧接口；结果仍带 `market_region=GLOBAL`）。
- 具体市场（ID/TH/MY/VN/PH/US）：只执行 `regions_applicable` 含该市场（或含 `GLOBAL`、或未填）的规则；其余进入 `rules_not_applicable`，**不计分、不伪造 pass**。
- 优先级：`generation.market_region` 快照 → `product.market_region` → `GLOBAL`；新生成时写入快照，重生成/历史版本仍沿用商品当前市场（旧快照为空时回退）。
- 平台层仍是附加检查：通用 8 条 `checks`、通用 `score`、导出闸门不改；平台分/是否通过仍看 `platform_checks`。

## 3. skipped 数据源语义

`rules_skipped` 保留原有 rule_id 列表；新增：

```json
{
  "rules_skipped": ["TIKTOK-IMAGE-001"],
  "rules_skipped_details": [{
    "rule_id": "TIKTOK-IMAGE-001",
    "platform": "tiktok",
    "market_region": "TH",
    "reason": "missing_data",
    "missing_fields": ["image.width", "image.height"],
    "detail": "缺少必需数据：image.width、image.height；暂无法自动判定，已转人工复核（不是通过）。"
  }],
  "rules_not_applicable": ["TIKTOK-COMPOSITION-003"]
}
```

- `reason=missing_data`：按 `requires_data` 逐个读取 data_id，字段缺失/为空且遗漏语义为 `skipped`。
- `reason=rule_not_implemented`：规则类型当前后端尚未自动判定（如纯视觉/价格/跨字段一致性），`missing_fields=[]`，仍转人工。
- `missing_data_semantics=hit`：缺失必需数据且契约要求判违规时，生成 `hit` 检查项（如成分缺失、必需尺码表缺失），不是 skip。
- `empty_data_semantics`：
  - `video.list=[]` → `TIKTOK-IMAGE-004` 直接 pass（明确无视频）；字段完全未采集 → skipped（`video.list` 缺失）。
  - `brand.name` 为空 → `TIKTOK-IP-002` pass；未提供品牌授权数据时不伪造 pass。
  - 宣称类规则（`claim` / `price_claim`）未命中宣称正则 → pass，不要求证据/价格字段；命中宣称但缺证据 → 按缺失语义 skipped，不伪造 hit/pass。
- `rules_applied` 仅包含实际生成检查项的规则（有 pass/warn/high），不含 skipped / not_applicable。
- 文本类规则（regex/长度/IP）在部分字段缺失时，如果已读到的文案确实命中，保留 hit；证据类规则在证据字段缺失时不会生成 pass/hit。

## 4. API 响应

`ComplianceOut` 新增：

- `market_region`：本次判定的目标市场（GLOBAL/ID/TH/MY/VN/PH/US）。
- `rules_version`：TikTok 为 `tiktok-1.4.0-2026-12-14`；非 TikTok 为 `generic-<engine>`，不再用 `0.3.1-llm` 冒充平台版本。
- `rules_applied` / `rules_skipped` / `rules_skipped_details` / `rules_not_applicable`。
- 既有 `platform` / `rule_sources` / `platform_checks` / `platform_score` 保留。

单条重检（`POST /compliance/{rule_id}`）：

- `PlatformComplianceCheck` 新增 `applicable`、`skipped`、`missing_fields`；
- 缺数据时 `level=pass` 仅为兼容旧 schema，但 `skipped=true` 并列出 `missing_fields`，文案明确“未自动判定”；
- 规则不适用于当前市场时 `applicable=false`，message 说明原因。
- 非 TikTok 仍走 `platform_fallback=true`、`platform_checks=[]`，`rules_applied` 为通用 8 条。

## 5. 实现位置

- `apps/api/app/models.py`、`app/db.py`、`apps/api/migrations/002_add_region_and_media_data.sql`
- `apps/api/app/schemas.py`（Product/ProductImage/ComplianceOut/PlatformComplianceCheck）
- `apps/api/app/services/platform_rules.py`（三态数据读取、地区过滤、skipped 策略、单条/批量、attach）
- `apps/api/app/routes.py`（上传/生成图片写宽高、产品新字段落库、generation 市场快照）
- `apps/api/app/services/compliance_llm.py` 不重写规则；通过既有 `attach_platform_fields` 透传新字段。

## 6. 测试与验证

```bash
cd apps/api
uv run pytest -q tests/test_platform_rules.py
uv run pytest -q
```

- 新增平台单测 8 条（共 14 条平台测试）：地区差异、GLOBAL 兼容、skipped 字段解释、图片宽高、空视频 pass、缺视频 skipped、5MB 视频命中、单条 skipped、单条市场不适用。
- 新增集成测试 2 条：产品地区/品牌/价格/OCR/视觉字段与上传图片宽高落库回读；合规响应含 `market_region`/`rules_skipped_details`/`rules_not_applicable`。
- 全量结果：**195 passed, 2 warnings**（2026-12-14，本地 Postgres + mock 模式）。
- 本机已执行 `init_db()` 验证 3 张表新列均可幂等补齐。

### 真实 4733 数据抽查（GLOBAL，旧数据）

- `generation 90775ef6-6734-4252-8bfa-328cb8c20fc5`：`market_region=GLOBAL`，平台检查 13 项，skipped 17 项，not_applicable 0 项；`TIKTOK-IMAGE-001` 因旧图片无宽高进 skipped（`image.width`/`image.height`），不伪造 pass。
- 这是 `GLOBAL=全量规则` 的兼容路径；商品设置具体市场后会按 `regions_applicable` 过滤。

## 7. 已知边界 / 未做

- 不切导出硬闸门（t79）。
- Shopee/Lazada 没有官方规则表，继续通用 8 条 + fallback；不伪造平台规则。
- 视频/价格历史/活动记录/检测报告/店铺资料等 t75 新表字段：本次仅提供 Product/ProductImage 过渡字段与 JSON 语义，缺的字段仍进 skipped（reason=missing_data 或 rule_not_implemented）。
- `skus.sizes` 读取 `content.skus`，没有时回退 `content.size_chart`，避免旧商品因尚未建 SKU 表而系统性跳过。
- 图片视觉分析只读 `Product.visual_analysis` / `video.visual_analysis` 过渡字段，未接入真实视觉模型；不具备时 skip。
