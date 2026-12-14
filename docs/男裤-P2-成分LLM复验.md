# 男裤 P2 成分 LLM 复验

任务：t63（attempt `437c3992-2330-4492-88fb-8052f8db6393`）。复验 t62 对 COMPOSITION 本地优先的修复；未改业务代码，未 commit。

## 结论

**通过。** COMPOSITION=high 时 UI 已显示指定两句原文；4744 连续 3 次稳定 `85 / 1 high / export_allowed=false`；4743 连续 3 次 `100 / 可导出`；4743 第 6 步 9 行且导出 200；伪造百分比仍被 blocked。

## 1. UI 弹窗文案（4744）

`IMG_4744`（男裤，Fabric=其他）第 4 步实际显示：

> 未填写真实纤维名称与百分比，不能导出；请按洗标在属性或合规修正中填写，例如 92% Polyester / 8% Spandex；不能用 care label 代替成分。

UI 文本逐字包含验收要求的：

- “按洗标在属性或合规修正中填写”（任务要求“按洗标填写纤维名称与百分比”）
- “不能用 care label 代替成分”

同时显示：`85 合规分`、`高风险 1`、`未通过`、`下一步（待解锁）`。截图：`交付文档/screenshots/men-panty/p2/t63-01-4744-prompt.png`。

## 2. 连续 3 次稳定性

使用同一 4744 generation，真实调用 `assess_compliance()` 三次，结果完全一致：

| 次数 | score | counts | export_allowed | rules_version |
|---|---|---|---|---|
| 1 | 85 | pass 7 / warn 0 / high 1 | false | 0.3.1-llm |
| 2 | 85 | pass 7 / warn 0 / high 1 | false | 0.3.1-llm |
| 3 | 85 | pass 7 / warn 0 / high 1 | false | 0.3.1-llm |

三次 COMPOSITION 的 message/suggestion 均逐字等于 `COMPOSITION_ACTION`；未出现 79 分、未新增 warn。

4743 同一方法连续 3 次：

| 次数 | score | counts | export_allowed |
|---|---|---|---|
| 1 | 100 | pass 8 / warn 0 / high 0 | true |
| 2 | 100 | pass 8 / warn 0 / high 0 | true |
| 3 | 100 | pass 8 / warn 0 / high 0 | true |

## 3. 4743 全链路

- 第 4 步：100，0 high，进入第 5 步。
- 第 6 步：9 行（5 标准套图 + 3 男模 + 1 AI 编辑），共 10 张含识别原图。
- `POST /api/v1/generations/{gid}/export`：**200**，`18,990,434` bytes。
- 截图：`交付文档/screenshots/men-panty/p2/t63-02-4743-100.png`、`t63-03-4743-step6.png`。

## 4. 伪造百分比

定向测试 `test_men_composition_fake_percentage_is_rejected` 覆盖：

- `100% care label`
- `fabric composition as per care label 100%`
- `92% Polyester / 8%`
- 合计 110%

全部判 COMPOSITION high / blocked；本次 2 个定向测试通过。

## 5. 自动化与静态检查

| 命令 | 结果 |
|---|---|
| `cd apps/api && uv run pytest -q` | **171 passed, 2 warnings in 22.20s** |
| 定向 `test_men_composition_fake_percentage_is_rejected test_llm_composition_local_message_stable` | **2 passed** |
| `uv run ruff check --select F401,F821,F841,E9 .` | **All checks passed** |
| `cd apps/web && pnpm lint` | **0 error / 0 warning** |
| `pnpm build` | **20/20 routes** |
| `pnpm exec tsc --noEmit` | **0** |
| `git diff --check` | **0** |

## 边界

- COMPOSITION 现在只按本地规则判级：LLM 不能放宽/加严，也不能改写本地固定文案；代价是放弃模型对成分语义的额外判断。
- 本地规则只能验证“格式真实”（纤维名 + 百分比合计 95–105），不能验证实物成分；仍需按洗标/检测报告人工复核。
