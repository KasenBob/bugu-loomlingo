# TikTok Shop 数据源收口（t81 后端）

日期：2026-12-14
范围：平台层仍为 **advisory**，不切换硬闸门；不改前端。

> 2026-12-15 t118 更新：视频数据源 missing 与显式 `videos=[]` 已区分——只有显式 `videos=[]` 按 IMAGE-004 pass；视频数据未采集/未提供进入 skipped/manual，不再当“没有视频”。ORIGIN-003 已补证书有效期/状态、BPOM/SPP-IRT/PSAT/product_registration_number 匹配以及 claim_pattern/证据校验；普通三品类无宣称仍 pass，有证书宣称但缺有效证据按 high。详见 `docs/修复-P1-规则.md`。

## 1. 修复 TIKTOK-ORIGIN-003 误报

- 规则里的 `required_by_category` 只对受管制品类生效：
  - `food_and_beverages`：BPOM / SPP-IRT / PSAT / product_registration_number
  - `consumer_health_supplements`：BPOM
  - `beauty_and_personal_care_cosmetics`：BPOM
- 普通服装（`bra` / `women_panty` / `men_panty` 等）不属于上述品类：缺失 `certifications` **不再判 high / skipped**，直接按不适用 pass；若标题/描述出现 BPOM/HALAL/认证等宣称且没有有效证据，ORIGIN-003 仍按 high（t118）。
- 受管制品类：商品未提供认证或提供的认证不匹配时，仍按规则判 high；提供对应认证后 pass。
- 品类来源按 `product.garment_type`、`attributes.category`（兼容别名与中文品类）解析。

## 2. 数据源收口语义

| 数据源 | t81 语义 |
|---|---|
| `video.list` / `video.*` | 只有显式 `videos=[]` 才视为“明确无视频”，视频类规则 pass；视频数据源未提供/未采集（missing）按 skipped/manual，不得当作“没有视频”（t118 修正）。有视频时读取 `width`/`height`/`size_bytes` 等真实元数据判限值。 |
| `pricing.market_reference` / `historical_price` / `activity_record` | 无促销、无比价/历史价宣称时不是必需数据，相关规则可 pass；命中促销或价格宣称后才要求，缺失则 skipped。 |
| `pricing.currency/list_price/sale_price/shipping_fee/tax` | 仍是价格规则的基础字段；缺失继续按 `missing_data_semantics` skipped。价格规则可判时校验非负与“标价 > 促销价”。 |
| 店铺/联系方式、视觉分析、OCR、认证、授权文件等 | 无法自动获取：保留 skipped，但 `rules_skipped_details` 明确列出 `data_id`、中文字段名、`manual_fields`、`field_reasons="人工未提供"`，`detail` 写明“已转人工复核（不是通过）”。 |
| 图片宽高 | 上传/生成图片时由服务端写入 `ProductImage.width_px/height_px`，可直接判定，不再要求人工提供。 |
| 商品属性 / 品类 | 从商品字段与 `attributes` 读取（自动填）。 |

## 3. 输出结构

`rules_skipped_details` 每条包含：
- `rule_id`、`platform`、`market_region`
- `reason`：`missing_data` 或 `rule_not_implemented`
- `missing_fields`：缺的 data_id 列表
- `missing_field_labels`：data_id → 中文字段名
- `manual_fields`：其中无法自动获取、需要人工提供的 data_id
- `field_reasons`：data_id → 中文原因（人工未提供 / 字段未提供）
- `detail`：中文说明，明确“不是通过”

`rules_version` 更新为 `tiktok-1.2.0-2026-12-14`（两份规则 JSON 的 `schema_version` 同步为 `1.2.0`）。

## 4. 改动文件

- `apps/api/app/services/platform_rules.py`：ORIGIN-003 品类收窄、视频空值语义、促销可选数据、价格规则、手工数据说明生成。
- `apps/api/tests/test_platform_rules.py`：更新视频测试；新增 ORIGIN-003 非受管制/受管制/有认证、无促销/有促销、人工未提供详情、价格基础校验相关断言。
- `docs/平台规则/tiktok.rules.json`、`apps/api/app/data/platform_rules/tiktok.rules.json`：`schema_version` 1.2.0。
- 本报告。

## 5. 验证

```bash
cd apps/api
uv run pytest -q tests/test_platform_rules.py   # 17 passed
uv run pytest -q                                # 198 passed, 2 warnings
```

`git diff --check` 通过。

## 6. 仍未做 / 边界

- 平台层仍是 advisory：不阻断导出/套图主链路，硬闸门留待后续任务。
- 店铺信息、OCR、视觉分析等仍无法自动采集的部分保持 skipped（人工未提供），不会伪造 pass。
- 价格规则只做基础非负/划线价校验；市场参考价与历史价的“异常”判定需要真实市场数据，缺失时仍人工复核。
- Shopee / Lazada 仍走通用 8 条，不伪造官方规则。
