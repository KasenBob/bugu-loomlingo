# 六项修复后 test_picture 真实图片全流程 E2E 报告

- 日期：2026-12-12 15:06–15:22（Asia/Shanghai）
- 执行：ops（t21），依赖 t16–t20 已完成
- 代码基线：`HEAD d4ec2dd` + 工作区未提交的 t16–t20 改动（`apps/api`、`apps/web` 均为最新运行版本；API 15:01 启动，Web build 15:05:16）
- 环境：API `http://127.0.0.1:8000`，Web `http://127.0.0.1:3000`，PostgreSQL `bugu` 库
- 结论：**真实图片全流程通过；六项修复 API + 浏览器逐项通过（19/19、26/26、8/8，共 53 项断言 0 失败）**。发现 1 个非阻塞兼容性缺陷（切换到缺 `size_chart` 的异常历史文案会白屏）与 3 个低风险项，详见第 8 节。

## 1. 真实数据与账号

| 项 | 值 |
| --- | --- |
| 测试账号 | `ops_e2e` / `OpsE2E-2026`（管理员；为本次 E2E 新建，未改现有账号密码） |
| 样衣产品 | `ed640307-c10b-4a8f-94cf-a7a649f9d019`，SKU `PN-20261212-217E`，名称「T21 六项修复E2E 真实样衣」 |
| 主图 | `assets/test_picture/IMG_4654.jpeg`（真实照片，700×1050 裁切展示） |
| 细节图 | `assets/test_picture/IMG_4647.jpeg`（真实照片） |
| 真实识别 | qwen3.7-plus，6.6s，`overall_confidence=0.8688`，8 属性；fabric 低置信已逐项确认 |
| 英文文案 | `32a688b2-2544-4c8f-873c-96743063248b`，合规 100，已确认，active |
| 中文原版 | `9b6510dc-6926-4190-a176-bd64e7177ece`（中文原版，96）；批量另生成 3 条 zh（tiktok/shopee/lazada 各 1） |
| 套图 | 5 张（main/selling/material/size/scene，来自真实主图） |
| 长图 | 1,408,838 B PNG |
| 套图 ZIP | 2,424,151 B（API）/2,424,150 B（UI 下载实测） |
| 素材包 | 2,704,461 B（API zh）/2,704,550 B（UI en 下载实测） |
| 截图 | `docs/交付文档/evidence/t21/screenshots/` 共 15 张（00–11 + probe） |
| 证据数据 | `docs/交付文档/evidence/t21/state.json`（token/product/en/zh/各阶段 results 与 API 证据） |

> 说明：为消除合规 LLM 抖动带来的不确定性，E2E 在真实识别/真实生成之后，通过 API 将英文文案编辑为满足服务端规则的事实描述（含 cm 尺码、US/EU 换算、广东普宁产地），再走服务端 `compliance/commit` 真实重算，**由服务端打分到 100**；未使用前端假分。合规文案质量不在本任务评估范围（由 t8/t17 覆盖）。

## 2. 全流程实测（真实图片）

1. 登录 admin → 上传主图 + 细节图（`POST /uploads`、`POST /products`、`POST /products/{id}/images`）→ 真实识别 `POST /recognize`。
2. 确认 8 个属性（低置信 fabric 逐项确认）→ 生成 en + zh（真实 LLM，96 分）→ 切 active=en → 编辑文案 → `compliance/commit` 服务端重算 100 → 确认。
3. 生成 5 张套图（主图/卖点/材质/尺码/场景），生成长图，导出套图 ZIP，下载素材包。
4. 浏览器（Playwright + 真实 Chrome）从 UI 重新走 6 步：登录 → step1 识别 → step2 属性 → step3 内容 → step4 合规 100 → step5 确认 → step6 套图/导出；刷新、后退/前进、越级访问均在浏览器内验证。
5. 六项修复另用 API 层断言覆盖负数分支（409/401/服务端分数）。

## 3. 六项修复逐项验证

| # | 修复点 | 结果 | 证据（实测值） |
| --- | --- | --- | --- |
| 1 | **active 版本一致**：生成/合规/套图/导出跟随所选版本，刷新不回退 | ✅ | 浏览器 step3 默认 active=en，刷新 2 次仍 en；API 切 active=zh(96) 后 workflow=step4，`?step=6` 重定向 `step=4&blocked=1` 并提示「请先完成合规检查并确保通过」，切回 en(100) 后 step6 恢复；UI 点「中文原版」tab → `PATCH active-generation`，active 变 zh、刷新仍保持，再点「English」恢复 en。phase C/D 全部 PASS |
| 2 | **未确认导出 409** | ✅ | 未确认 en：`POST /generations/{id}/export` → 409「请先确认对外文案后再导出」；`GET /products/{id}/images/export` → 409 同文案；非 active 版本 confirm → 409「只能确认当前文案版本」 |
| 3 | **低分套图 409** | ✅ | active 切 96 分 zh：`POST /products/{id}/image-set/generate` → 409「当前文案未通过合规检查，请先完成第 4 步」；浏览器越级 step6 被拦到 step4&blocked=1 |
| 4 | **compliance commit 服务端分数** | ✅ | 构造 8 条全 `pass` checks + 恶意文案提交：服务端重算 **10 分**（2 warn/6 high），落库 10 与响应一致，伪造 checks 无法提分；随后真实文案 commit 得 100 |
| 5 | **批量中文原版** | ✅ | `generations/batch` 返回 12 条 = 3 zh + 9 外语（tiktok/shopee/lazada 各 1 zh），耗时 61.5s；已确认 zh 未被批量清理 |
| 6 | **未登录写接口 401** | ✅ | 未登录 `POST /products`、`POST /products/{id}/generate` 均 401「请先登录」；t19 参数化矩阵覆盖 19 个写端点 |

补充验证（与修复相关）：
- 96 分 active 版本 `confirm` 返回 200（确认不卡分数，t16 设计），但生成套图仍 409。
- 100 分确认后 image-set 返回 5 张，kind 齐全。
- 已确认 zh 导出 200（2,704,461B）。
- 登录失效：t20 全站 401 浮层逻辑由 t20 自测；本次 E2E 未重复制造 token 过期场景（未纳入本次断言，见第 8 节）。

## 4. 刷新 / 返回 / 越级

| 场景 | 结果 |
| --- | --- |
| step3 刷新 2 次 | ✅ active 选择不回退（en 文案不变） |
| step6 刷新 3 次 | ✅ 仍 step6，套图/导出按钮可用 |
| 浏览器后退 | ✅ 回到 step5 |
| 浏览器前进 | ✅ 回到 step6 |
| `?step=6` 且 active=96 分 | ✅ 拦回 `step=4&blocked=1`，显示合规提示 |
| 恢复 100 分 en | ✅ step6 恢复 |
| 非法 `?step=9` | ⚠️ 渲染第 6 步、未越级；URL 保留 `step=9`（无功能影响，低优先） |

## 5. 控制台 / 网络

- 5xx：**0**
- 主链路 4xx：**0**（409/401 均来自预期负数用例）
- 控制台：仅 1 条 404（`/favicon.ico` 缺失，非业务资源；不影响功能）
- 首屏偶发一次 "This page couldn't load"（Next 首次请求时），重试即恢复；未稳定复现。

## 6. 截图

`docs/交付文档/evidence/t21/screenshots/`：
`00-login.png`、`01-step1.png`、`02-step2.png`、`03-step3.png`、`04-step4.png`、`05-step5.png`、`06-step6.png`、`07-step6-refresh.png`、`08-blocked-step4.png`、`09-restored-step6.png`、`10-active-zh.png`、`11-active-en.png`，`ui-export.zip`/`ui-material.zip`（UI 下载产物）、`probe-zh.png`（R1 缺陷复现）。

## 7. 复现命令

前置：API 8000、Web 3000 运行最新工作区代码；`assets/test_picture/` 存在；Playwright 依赖已装（`playwright-core` + 本机 Chrome）。

```bash
cd "/Users/kasenbob/Documents/DSH/Workplace/布谷织译"

# 阶段 A：真实上传/识别/生成/编辑/合规 100/确认（创建新样衣，写入 state.json）
node docs/交付文档/evidence/t21/phase-a.mjs

# 阶段 B：六项修复 API 守卫（409/401/服务端分数/批量/套图/长图/导出）
node docs/交付文档/evidence/t21/phase-b.mjs

# 阶段 C：浏览器六步 UI、刷新/返回/越级、下载与控制台/网络
node docs/交付文档/evidence/t21/phase-c.mjs

# 阶段 D：active 选择 UI 一致性（中文原版 tab 切换 + 刷新）
node docs/交付文档/evidence/t21/phase-d.mjs
```

证据汇总：`docs/交付文档/evidence/t21/state.json`（`results_a..d`）。

测试数据清理：早期失败样衣 `dbad6d9e-56f6-4ed7-9016-e7b5e4fb90f0` 已通过 `DELETE /api/v1/products/{id}` 删除（204）；`ed640307…` 保留作为可演示样衣；`ops_e2e` 账号保留（可复用）。

## 8. 失败项与风险

**失败项（阻塞）：无。** 六项修复与真实全流程均通过。

| # | 级别 | 问题 | 建议 |
| --- | --- | --- | --- |
| R1 | 低-中 | step3 切换到「中文原版」时，若该 generation 的 `content.size_chart` 缺失（历史/人工构造异常行），前端白屏：`TypeError: Cannot read properties of undefined (reading 'map')`，堆栈落在 `size_chart.map`。本次由伪造测试行触发；正常生成数据均含该字段；恢复该行内容后 phase D 8/8 通过 | 前端渲染前判空：`(content.size_chart ?? []).map(...)`（`studio-step` 尺码表） |
| R2 | 低 | `?step=9` 不重写 URL（仅渲染合法步骤，无越级） | 可选：规范化 URL 到当前可到步骤 |
| R3 | 低 | 长图接口只校验“有图片”，不校验 active 已确认/100 分；套图 ZIP 与 generation 导出有确认门禁 | 若长图需对外交付，建议与套图一致加 confirmed+score 门禁 |
| R4 | 低 | 首次页面加载偶发浏览器错误页（Next 冷启动），重试恢复 | 部署侧预热/健康检查覆盖页面路由（运维范围） |

同时说明：本次 E2E 未覆盖「token 过期 → 全局 401 浮层回跳」（t20 自测项），也未覆盖 1440 视口（t15 已覆盖），不影响本任务验收。

## 9. 结论

- 六项修复在真实数据、真实 LLM、真实浏览器下全部通过，且服务端守卫（409/401/重算分）与前端状态（active/刷新/越级）一致。
- 真实图片从上传识别到套图/长图/ZIP 全链路可用，产物尺寸与图片内容经人工核对（见截图）。
- 唯一新发现为 R1 兼容性白屏（异常历史数据触发），不阻塞本次验收；建议后续用一行判空修复。
