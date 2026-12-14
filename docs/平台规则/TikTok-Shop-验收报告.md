# TikTok Shop 平台规则接入验收报告

- 验收日期：2026-12-14
- 范围：t70 后端平台规则 + 合规页平台字段（工作区未提交代码，不以 commit 为基准）
- 数据：本地 QA 库；主要样本 IMG_4743（男裤，UTO 灰平角，TikTok/en/stable）、IMG_4744（男裤，黑平角，TikTok）、IMG_4733（女裤，TikTok）
- t72 结论：**不通过**（1 个 P1；功能主路径可用，但“成分缺失”路径丢失全部平台字段）
- t74 复验结论：**通过（有限制）**（t73 修复后：成分缺失仍有平台字段；标题上限规则生效；平台层仍为 advisory）

## 一、结论摘要

平台规则文件、判定、来源追踪和合规页展示已经接通，正常 TikTok 文案可以返回平台 checks、source_url、effective_date；Shopee/Lazada 也正确 fallback。**但通用规则 COMPOSITION 为 high 时，`_normalize` 提前 return，导致平台字段整体丢失**。因此验收项 1 的“成分缺失”样例不满足；另外规则表没有“标题最大长度”规则（P2）。

## 二、验收结果

| # | 验收项 | 结果 | 证据 |
|---|---|---|---|
| 1 | TikTok 至少 4 条可复现命中，含 rule_id/platform/source_url/effective_date | **失败（P1）** | 4+ 命中样例通过；但成分缺失样例只返回通用 8 条，platform=None、platform_checks=0 |
| 2 | 通过样例不误报；单条重检只查当前规则 | 通过 | 4743 的 ABSOLUTE/COMPOSITION/EFFICACY/TITLE 单条均 pass；单条 API 只返回 1 条 |
| 3 | Shopee/Lazada fallback，不误用 TikTok | 通过 | 两者均 platform_fallback=true、generic-0.3.1-llm、platform_checks=0 |
| 4 | 版本/来源/effective_date 在 API 与页面显示，来源可点 | 通过（重启 3000 后） | 页面显示版本、18 项平台 checks、8 个来源页、26 个来源链接、生效日期 |
| 5 | 三品类不回归；177+ pytest、lint、tsc、build、diff | 通过 | 183 passed；lint/tsc/build/diff 均 0；4743/4733 export 200，4744 85 分 409 为业务闸门预期 |
| 6 | 报告与截图 | 通过 | 本报告；`docs/交付文档/screenshots/tiktok-rules/` |

## 三、P1：成分缺失时平台字段整体丢失

复现：

```bash
# 在 7fbaa... 的合成 generation 上，把 content.fabric 改为 only care label（不写纤维/百分比），再 POST /compliance
POST /api/v1/generations/{id}/compliance
```

实际返回：

```json
{
  "score": 61,
  "platform": null,
  "platform_fallback": null,
  "platform_checks": [],
  "rule_sources": [],
  "rules_version": "0.3.1-llm",
  "checks": [ ... 仅通用 8 条 ... ]
}
```

根因：`apps/api/app/services/compliance_llm.py:257-259`

```python
if local_by_id["COMPOSITION"]["level"] == "high":
    local_report["rules_version"] = RULES_VERSION
    return local_report
```

该早退发生在 `_finish` 附加平台字段之前，所以只要成分高风险，TikTok 的 title/efficacy/absolute/origin 等规则也不会出现在响应里。预期是：即使通用合规被成分阻断，平台附加报告仍应返回（平台报告本来就不参与导出闸门）。

修复建议：把平台字段附加移到早退之前，或把早退改为“先组装完整 local_report，再 attach_platform_fields，再返回”；并补一条 pytest：`composition=high` 时 `platform_checks` 仍 >0、`platform == "tiktok"`。

页面表现（`t72-02-composition-no-platform.png`）：4744 显示“通用规则 0.3.1-llm”、`TikTok 平台规则明细（附加）已判 0 项`、`规则来源 0 个页面`，而它明明是 TikTok 商品——与 API 缺失一致。

## 四、通过项与证据

### 4.1 平台命中与字段

在 TikTok 合成文案上（fabric 合法、标题/正文故意放功效/绝对化/缺原产地）得到：

- `platform=tiktok`
- `rules_version=tiktok-1.0.0-2026-12-14`
- `platform_checks=18`
- `platform_score=34`
- 命中：`TIKTOK-ORIGIN-001` high、`TIKTOK-CLAIM-EFFICACY-001/002` high、`TIKTOK-ABSOLUTE-001` high、`TIKTOK-DESC-FORMAT-001` warn
- 每条命中含 `rule_id`、`platform`、`source_url`、`source_title`、`effective_date`

4743 的真实 TikTok 报告：18 项平台 checks、79 分；`TIKTOK-ORIGIN-001` high（商品属性原产地缺失）、`TIKTOK-IMAGE-003` warn（图片 12 张 > 9）；通用合规仍为 100，未改变导出分。

### 4.2 单条重检

- `POST /generations/{gid}/compliance/TIKTOK-ABSOLUTE-001` → 仅 1 条，pass
- `TIKTOK-CLAIM-EFFICACY-001` → 仅 1 条，pass
- `TIKTOK-COMPOSITION-001` → 仅 1 条，pass
- `TIKTOK-TITLE-FORMAT-001` → 仅 1 条，pass（该规则只校验 MY 标题最少 25 字符）

没有重新执行通用 8 条，也没有返回其他平台规则。

### 4.3 非 TikTok fallback

用 4743 内容复制出 Shopee/Lazada 两个 generation：

| 平台 | platform_fallback | rules_version | platform_checks | rule_sources |
|---|---|---|---|---|
| shopee | true | generic-0.3.1-llm | 0 | 0 |
| lazada | true | generic-0.3.1-llm | 0 | 0 |

未出现任何 `TIKTOK-*` 规则。

### 4.4 页面展示

`t72-01-compliance-ui.png`（重启 3000 后）：

- 顶部：`vtiktok-1.0.0-2026-12-14`、`已判 18 项`
- `TikTok 平台规则明细（附加）`：18 条，含 `COMPOSITION/SIZE_CHART/ORIGIN/IMAGE/CLAIM_EFFICACY/ABSOLUTE/PROMO/IP/基础信息`
- `规则来源`：8 个页面，例如 `Product Titles...`（生效 2026-12-10）、`Misleading Product Listings...`（2025-06-12）等
- DOM 中 26 个 `seller-*.tokopedia.com` 来源链接，`target=_blank`，可打开发布页面

说明：首次验收时 3000 仍是旧构建，页面只显示规则版本、没有平台区块；`pnpm build` 后重启 `pnpm start --port 3000` 即恢复。这是部署/进程问题，不是页面代码缺失。最终验收以重启后的页面为准。

## 五、P2 与限制

### 5.1 没有“标题最大长度”规则（P2）

`tiktok.rules.json` 的标题规则只有 `TIKTOK-TITLE-FORMAT-001`（MY 至少 25 字符），没有 max length。实测把标题扩到 300 字符后，18 条平台规则中 `TIKTOK-TITLE-FORMAT-001` 仍 pass，`TIKTOK` 不作拦截。验收要求虽写“标题超长/禁用功效/绝对化/成分缺失等至少 4 条”，当前可复现的是 origin/efficacy/absolute/desc 等，标题超长没有独立规则。若要覆盖，需要新增如 `TIKTOK-TITLE-MAX-001` 并绑定地区上限。

### 5.2 地区差异（限制，不是缺陷）

规则表标注了 `region/regions_applicable`，但当前请求没有“目标地区”输入；报告和页面展示的是规则层默认/适用地区。已知待确认项（TH 页面时效、MY 视频大小冲突等）仍按 t69 调研的 confidence 标注，不应被视为所有地区同时生效。上线前需按店铺站点选择地区并复核来源页。

### 5.3 全量 4743 的 origin/image 提示

4743 通用合规 100，但平台 origin high（属性原产地缺失）和 image warn（12 张 >9）是数据完整性问题，不是规则误报；单条规则对合规文案均 pass。若验收要求“全量 0 命中”的通过样例，需要另造一个属性/图片都满足的平台样例，当前 4743 不具备。

## 六、回归

| 命令/检查 | 结果 |
|---|---|
| `cd apps/api && uv run pytest -q` | 183 passed, 2 warnings（25.74s） |
| `cd apps/web && pnpm lint` | 0 |
| `cd apps/web && pnpm exec tsc --noEmit` | 0 |
| `cd apps/web && pnpm build` | 0（20 路由） |
| `git diff --check` | 0 |
| 4743 ZIP export | 200，TikTok 18 平台 checks 不影响导出闸门 |
| 4744 export | 409（通用 85，业务闸门预期） |
| 4733 export | 200（重新合规后 100） |

## 七、截图

- `../交付文档/screenshots/tiktok-rules/t72-01-compliance-ui.png`：TikTok 完整平台区块、18 项、来源/生效日期
- `../交付文档/screenshots/tiktok-rules/t72-02-composition-no-platform.png`：4744 成分高风险时平台区块 0 项（P1 页面表现）

## 八、建议

1. **P1 必修**：`compliance_llm.py` 早退路径补平台字段，并补回归测试。
2. P2：补标题最大长度规则，或在验收标准中明确不做标题 max。
3. 部署：前端平台 UI 需要 rebuild + restart；旧进程不会自动加载 `.next` 新页面。
4. 规则地区：增加目标地区参数/展示，避免把不同站点的规则混为同一版本。

**最终结论：不通过。** P1 修复并补测试后可复验；平台规则主体功能与 UI 已可用。


---

## 九、t74 复验：t73 修复确认

复验日期：2026-12-14；范围：t73 的 `attach_platform_fields` 早退修复 + `TIKTOK-TITLE-FORMAT-002`（max=255, warn）。只验收，不改业务代码；后端 8000 已重启加载 t73 工作区代码。

### 9.1 P1 已修复

成分缺失样例（TikTok，通用 `COMPOSITION=high`，85 分）：

- `platform=tiktok`
- `platform_checks=19`
- `rules_version=tiktok-1.0.0-2026-12-14`
- `rule_sources=9`
- 平台命中：`TIKTOK-COMPOSITION-001` high、`TIKTOK-ORIGIN-001` high、`TIKTOK-IP-003` high；均带 `source_url`/`effective_date`

UI `t74-01-composition-platform.png` 不再显示“0 项平台规则”：显示 19 项平台 checks、9 个来源页、来源链接和生效日期。唯一限制是通用闸门仍为 85/未通过（成分高风险），但平台附加报告不再丢失。

### 9.2 P2 标题上限已修复

| 标题长度 | TIKTOK-TITLE-FORMAT-001 | TIKTOK-TITLE-FORMAT-002 |
|---|---|---|
| 300 | pass | **warn**（超过 255 字符） |
| 255 | pass | pass |
| 25 | pass | pass |
| 24 | **warn**（少于 25） | pass |

TITLE-FORMAT-002 命中带：
- `source_url=https://partner.tiktokshop.com/docv2/page/diagnose-and-optimize-product-202411`
- `effective_date=2026-09-07`

UI `t74-02-title300-warn.png` 中可见“商品标题超过 255 个字符，可能被平台截断或审核拒绝”及来源/生效日期。

### 9.3 其他复验

- 4+ 命中：合成 TikTok 样例得到 6 条非 pass（composition/origin/efficacy/absolute/title/desc），均带 source/effective_date。
- 单条重检：`TIKTOK-ABSOLUTE-001` 只返回当前 1 条 high。
- Shopee/Lazada：fallback 逻辑未变，仍 `platform_fallback=true`、`generic-0.3.1-llm`、`platform_checks=0`。
- 三品类：4743 100/export 200，4733 100/export 200，4744 85/export 409（业务闸门预期）；套图/确认未改。
- 回归：pytest `185 passed`；ruff、lint、tsc、build、`git diff --check` 均 0。
- 平台层仍为 advisory：页面明确“平台规则当前为附加提示，不参与导出”，导出只看通用合规分；4743 平台 79（含 origin high/image warn）仍可 export 200。

### 9.4 t74 结论

**通过（有限制）**。t72 的 P1/P2 均已修复并验证；剩余限制是规则地区未参数化（沿用 t69 的地区差异/待确认项）以及平台层仅 advisory，不影响导出闸门。
