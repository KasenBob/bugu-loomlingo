# 男裤 MVP 验收报告（men_panty）

- 日期：2026-12-14
- 工作区：当前未 commit 的 t55/t56 代码（api 8000、web 3000）
- 真实样衣：`assets/test_picture/IMG_4743.jpeg`（UTO 灰平角，主 E2E）、`assets/test_picture/IMG_4744.jpeg`（黑平角，防过拟合）
- 结论：**通过（有限制）**。

## 1. 验收结论摘要

| # | 验收项 | 结果 |
|---|---|---|
| 1 | 新建可选男裤、garment_type、8 属性、腰/臀尺码刷新保留 | 通过（真实 4743/4744） |
| 2 | 识别/确认/文案/合规走男裤分支，无 bra/文胸/女裤/胸围 | 通过（标题/描述无禁用词；详见限制 2） |
| 3 | 第 6 步男模三角度、角标、AI 多图编辑、无 2D composite | 通过 |
| 4 | 男裤 ZIP/素材包、腰/臀 CSV、长图、20 张上限 | 通过 |
| 5 | 文胸/女裤回归 | 通过（t44/t56 证据 + 165 tests） |
| 6 | pytest/lint/tsc/build/diff | 全通过 |
| 7 | 报告与截图 | 本报告；`docs/交付文档/screenshots/men-panty/` |

**真实样衣结论：已验证，不是构造图。** 4743 全六步，4744 识别/属性/尺码/文案。

## 2. 真实样衣与数据

### 2.1 IMG_4743（UTO 灰平角，主 E2E）
- 商品：`4e96043c-c4f8-4264-bd83-7a15bb706fbd` / `PN-20261214-088C`
- 识别模型：qwen3.7-plus；garment_type=`men_panty`
- 8 属性：品类=男裤、腰型=中腰、版型=平角裤、面料=其他、工艺=U凸立体、风格=运动、裆部=U凸、卖点=舒适（低置信度 50%，人工确认）
- 尺码表：S 70–74/88–92；M **76–80**/93–97；L 80–86/98–104；XL 87–94/105–112（M 故意改成 76–80，刷新后保留，并进入 listing/CSV）
- 合规：先 70（成分/Fabric other + 原产地缺失）；补齐 `92% Polyester / 8% Spandex` 与 `Made in China` 后 **100 分**。
- 第 5 步：修改后文案无 neck/bra/女裤；尺码表腰/臀。
- 第 6 步：5 张标准套图 + 3 张男模 + 1 张 AI 编辑 = 9 行（UI 计原图共 10 张）。

### 2.2 IMG_4744（黑平角，防过拟合）
- 商品：`cbb2c2ea-ecb8-49cd-8e9a-084ef4515ae4` / `PN-20261214-52FF`
- 8 属性：品类=男裤、腰型=中腰、版型=平角裤、面料=其他、工艺=U凸立体、风格=运动、裆部=U凸、卖点=舒适
- 尺码：S 70–74/88–92、M 75–79/93–97、L 80–86/98–104、XL 87–94/105–112
- 标题：`Men's Sport Boxer Briefs Mid-Rise U-Pouch Comfort S-XL`
- 描述：无 bra/文胸/女裤/胸围/neck；含 waist/hip 量法、Made in China、制造商
- 合规 100；5 标准 +3 男模 = 8 行（t56 E2E 导出 19 文件，17.3MB）
- 结论：不是只对 4743 过拟合。

## 3. 联调过程

### 3.1 新建与属性
- `/start` 三选一：文胸 / 女裤 / 男裤；选男裤后步骤条“男裤”，字段切换为 8 项，拍摄要求为“平铺正面，腰头、囊袋/前裆和裤腿完整入镜”（t56-09）。
- 4743 由真实文件 `/uploads` + `/products` 创建；第 2 步起全部走 UI。
  - 工具无原生 `setInputFiles`，浏览器 file input 注入在本轮只验证到选择/错误提示；真实上传走与 UI 相同 API。**这是 QA 自动化限制，不是产品限制。**
- 第 2 步截图 `t57-01-step2-8attrs.png`：8 属性，无杯型/肩带/花边/下胸围；腰/臀表。
- 尺码 M 改为 76–80 后保存，刷新仍是 76–80；后续 listing/CSV 同步。

### 3.2 内容与合规
- 4743 首次 listing：
  - 标题 `Men's Sports Boxer Briefs Mid Waist U-Pouch 3D Fit Tagless Comfort`
  - 描述无 bra/文胸/女裤/胸围；但出现 `sewn neck label`/`back neck` 的**身体部位模板残留**（P2，见限制 2）。
- 合规第一次 70：`Fabric: other` 与缺原产地。
- 在合规页补成分后仍 79（描述正文仍 `Fabric: other`）；通过 PATCH 当前 generation 文案把
  - `neck label` → `waistband label`
  - `Fabric: other` → `Fabric: 92% Polyester / 8% Spandex`
  - 追加 `Made in China.`
  后重检 **100**（`t57-02-step4-100.png`）。这一步暴露了“合规页成分字段已改、描述正文仍是占位符”的 P2 联动问题。

### 3.3 第 6 步
- 生成 5 张标准套图：主图/卖点/材质/尺码/场景；尺码图 Waist/Hip，M 76–80。
- 男模三角度：正面腰胯、侧身 35°、侧身 65°；无头/脸/颈/肩；角标正确。
- 检查：
  - UTO 腰头 logo 保留；
  - U 凸囊袋保留；
  - 灰色网眼/面料大体保留；
  - 模型腿部长度/侧缝/体毛为生成内容，商品结构有轻微重绘，店详需人工复核。
- AI 多图编辑：201，角标 `AI 编辑·正面`；`t57-04`/`t57-07`。无 2D composite 入口（文本中无“商品保真合成”）。
- 生成图：
  - `ai-model-front.png` 1.98MB
  - `ai-model-angle35.png` 2.11MB
  - `ai-model-angle65.png` 2.21MB
  - `ai-model-edit.png` 950KB（保留一张）
- 截图：`t57-03-step6-9.png`、`t57-07-final.png`、`t57-06-4743-ai-compare.png`。

### 3.4 长图/导出
- 长图：**1200×12800**，9.70MB；包含 5 标准 +3 男模 +1 编辑，尺码表 Waist/Hip，M 76–80；无 bra/胸围。
- ZIP：**20 个文件，18.99MB**，含：
  - `images/set/01-main.png`…`05-scene.png`
  - `images/set/06-ai-model-front.png`、`07-ai-model-angle35.png`、`08-ai-model-angle65.png`、`09-ai-model-edit.png`
  - `images/long-image.png`、`size_chart.csv`、`listing.md/txt`、`attributes.json`、`compliance_report.json`、`manifest.json`
- `size_chart.csv`：
  `size,waist_cm,hip_cm`
  S 70–74,86–90；M **76–80**,93–97；L 80–86,98–104；XL 87–94,105–112
- 素材包同 ZIP 内容；`manifest.json` 的 `generation.mock=false`、compliance score=100。

### 3.5 20 张上限
- 先补 10 张 uploaded 到 20 张。
- 实测：
  - 男模三角度按钮 disabled，提示“当前 20 张，生成三角度模特需 3 张，剩余不足 3 张（单款上限 20 张）”。
  - AI 多图编辑按钮 disabled，提示“当前 20 张，已满 20 张（单款上限），删除一些图片后才能多图编辑”。
- 截图 `t57-05-cap-20.png`。
- 清理：删除本轮 10 张 cap 上传，4743 恢复 9 行；最终无测试垃圾。

## 4. 自动化

| 命令 | 结果 |
|---|---|
| `cd apps/api && uv run pytest -q` | **165 passed, 2 warnings in 24.65s** |
| `uv run ruff check --select F401,F821,F841,E9 .` | **All checks passed** |
| `cd apps/web && pnpm lint` | **0 error / 0 warning** |
| `pnpm exec tsc --noEmit` | **0** |
| `pnpm build` | **20/20（13 static + 7 dynamic）** |
| `git diff --check` | **0** |

> tsc 需在 clean `.next` 后执行；复用旧 `.next/types` 会有 `LayoutProps` 重复声明（t50 已记录，与本次代码无关）。

## 5. 回归

- **文胸**：t44 真实文胸 5 标准+3 模特、ZIP/长图/合规 100 证据仍有效；第 6 步无男模/多图编辑（t44-05）。
- **女裤**：t56 截图显示女裤第 6 步仍为腰胯/腿部三角度 + 多图编辑，无 2D composite；t44 的 4733 合成路径有独立证据。
- 165 tests 覆盖 bra/women/men 的字段、尺码列、模板、模型 presentation、导出；t55 期间误改女裤描述的 5 个回归已恢复。

## 6. 限制 / 残留问题

1. **P2：男裤文案模板仍有身体部位残留**  
   4743 首次生成 `back neck` / `sewn neck label`，男裤应是 `back waistband` / `waistband label`。已在本轮测试数据中修正，但模板/LLM 仍可复现；4744 未出现。属文案质量，不阻断 MVP。
2. **P2：`Fabric: other` 与合规编辑联动**  
   合规页改完成分后，描述正文仍保留 `Fabric: other`，需二次编辑正文才能 100；4743 实测 70→79→100。建议后续把 composition 同步进 generation description，或在生成时把 unknown fabric 写成可读占位而不是 “other”。
3. **P2：`KN-SIZE-011` 的来源标签仍写“女裤腰围/臀围换算”**  
   4743 生成依据里出现“尺码库 · 女裤腰围/臀围换算”，正文是中性腰/臀；不影响标题/描述，但男裤场景出现“女裤”来源，建议拆分/改中性标签。
4. **P2/限制：男模角度为近似值**  
   35°/65° 为模型近似，65° 画面仍偏 40° 左右；商品腿部长度、侧缝、体毛有重绘，必须人工复核。符合产品“实验辅图、不替代主图”的定位。
5. **P3：本轮上传动作通过 API 完成**  
   真实文件与真实接口；浏览器原生 file input 未完成（工具限制），第 2–6 步 UI 全链路真实。4744 的 t56 E2E 使用浏览器注入 File，属独立证据。
6. **P3：一次 UI 点击多图编辑 + 一次 API 调用生成了两张编辑图**  
   删除重复后保留 1 张；最终数据干净。说明多图编辑按钮可能在无指令时直接使用默认底图生成，UX 需产品确认。

## 7. 截图索引

- `docs/交付文档/screenshots/men-panty/t57-01-step2-8attrs.png`：8 属性 + 腰/臀表
- `docs/交付文档/screenshots/men-panty/t57-02-step4-100.png`：合规 100
- `docs/交付文档/screenshots/men-panty/t57-03-step6-9.png`：5 标准 + 3 男模
- `docs/交付文档/screenshots/men-panty/t57-04-step6-edit.png`：AI 多图编辑
- `docs/交付文档/screenshots/men-panty/t57-05-cap-20.png`：20 张禁用
- `docs/交付文档/screenshots/men-panty/t57-06-4743-ai-compare.png`：源图/三角度/编辑对照
- `docs/交付文档/screenshots/men-panty/t57-07-final.png`：最终第 6 步（9 行）
- t56 历史证据：`t56-01-step2-attributes.png`、`t56-02-step2-sizechart.png`、`t56-03-step3-content.png`、`t56-04-step4-compliance.png`、`t56-05-step5-sizechart.png`、`t56-06-step6-panel.png`、`t56-07-step6-model3.png`、`t56-08-size-card.png`、`t56-09-new-three-categories.png`、`t56-10-step6-edit.png`、`t56-11-ui-e2e-long.png`、`t56-12-product-list.png`

## 8. 最终结论

**通过（有限制）**：男裤品类、8 属性、腰/臀尺码、男装文案、男模三角度、多图编辑、长图/ZIP/20 张上限、文胸/女裤回归均通过；真实 4743/4744 均验证。限制集中在文案模板/来源标签与 AI 男模近似角度，不构成 MVP 阻断，但不能把 AI 男模当真实主图。
