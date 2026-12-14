# 男裤 t55 checkpoint（暂停）

- 时间：2026-12-14 10:44（Asia/Shanghai）
- 状态：按 captain 要求暂停，**未 commit**；当前工作区可运行，测试未跑全量。
- 任务：t55 / attempt `4afef91f-1a31-41f6-bdd4-7916bf488f5c`
- 目标：新增 `men_panty` 男裤第三品类（平角/三角 MVP），文胸/女裤不回归；不做 2D composite。

## 一、已完成

### 1. 数据契约与字段
- `apps/api/app/schemas.py`：`GarmentType` 增加 `men_panty`；`ProductCreate/ProductOut` 支持。
- `apps/api/app/models.py`：`Product.garment_type` 注释补充 men。
- `apps/api/app/services/annotation.py`：新增 `MEN_PANTY_FIELDS` 与 `FIELDS_BY_GARMENT["men_panty"]`；8 字段：
  `category/waist_type/fit/fabric/craft/style/gusset/selling_points`。
- 女裤/文胸字段集保持原样，老数据默认 bra。

### 2. 识别
`apps/api/app/services/recognition.py`
- 新增 `MOCK_ITEMS_MEN`、男裤字段选项、男裤识别 prompt。
- `recognize()` / `recognize_with_qwen()` / `_normalize_items()` / `_mock_result()` 全链路支持 `garment_type=men_panty`。
- 拒绝 `cup/strap/lace/bust` 字段；版型限定平角/三角/运动/宽松。

### 3. 文案与 LLM
`apps/api/app/services/content.py`
- 新增 `MEN_FIT/MEN_CRAFT/MEN_STYLE/MEN_GUSSET/MEN_SELLING`、`SOURCES_MEN`、`DEFAULT_MEN_SIZE_CHART`（S 70–74/88–92，M 75–79/93–97，L 80–86/98–104，XL 87–94/105–112 cm）。
- 新增 `_is_men`、`_contains_women_terms`、`_men_titles/_men_bullets/_men_description/_men_keywords`。
- 标题/文案走男裤模板，含 `Measure your waist and hip`、`made in China`；不出现 pants/panty/women/bra/underbust/bust。
- `build_listing` 增加男裤模型输出兜底：命中女裤/文胸/外裤/Other 占位词时回落男裤模板。
`apps/api/app/services/llm.py`
- 男裤 facts、system 角色、prompt 规则（男模腰胯/腿部、禁 bra/女裤/胸围）。
`apps/api/app/services/retrieval.py`
- 男裤按 8 字段检索；过滤 `KN-SIZE-003/007` 文胸尺码知识，避免 Sources 出现下胸围。

### 4. 合规 / 渲染 / 导出 / 路由
- `apps/api/app/services/compliance.py`、`compliance_llm.py`：男裤量体词为 waist/hip；聚拢等文胸功效词不误报；男裤规则仍 8 条。
- `apps/api/app/services/detail_page.py`：男裤标题/标签/尺码表头 `Size/Waist/Hip`、`Measure your waist and hip`。
- `apps/api/app/services/image_set.py`：男裤 size/material/scene 卡；不出现 Underbust/Bust。
- `apps/api/app/services/export.py`：男裤 Markdown/CSV 表头 `waist_cm/hip_cm`。
- `apps/api/app/routes.py`：创建/确认/识别/尺码/标注按 `garment_type` 分流；男裤尺码默认表与校验；AI 模特图支持男模 lower-body 3 角度。

### 5. 测试
新增 `apps/api/tests/test_men_panty.py`，7 个用例：
- 字段契约（8 字段、无 bra 字段）
- mock 识别 + 真实 prompt 含男模/不含女裤字段
- LLM facts 只含男裤字段
- 模板标题/文案/关键词无 women/bra/pants
- 合规 waist/hip、聚拢不误报
- detail 长图 Size/Waist/Hip
- 六步 API 链路 200（上传→识别→确认→生成→合规→套图→长图→导出）

**已跑测试**：
- `uv run pytest -q tests/test_men_panty.py` → **7 passed**
- 既有 `test_women_panty/test_recognition/test_image_edit/test_compliance` → **33 passed**
- **未跑全量 pytest**。

### 6. 真实图 E2E（已跑）
两张真实图已复制到 `apps/api/data/uploads/`（运行时文件，未入库）：
- `men-4733-real.jpeg`（源 `assets/test_picture/IMG_4743.jpeg`，灰平角 UTO）
- `men-4744-real.jpeg`（源 `assets/test_picture/IMG_4744.jpeg`，黑平角）

真实 Qwen（`qwen3.7-plus`，非 mock）结果：
- 4743：category 男裤 / waist_type 中腰 / fit 平角裤 / craft U凸立体 / gusset U凸 / style 运动 / fabric 其他 / selling_points [舒适]；latency 6553ms。
- 4744：category 男裤 / waist_type 中腰 / fit 平角裤 / craft 无痕裁剪 / gusset U凸 / style 休闲 / fabric 其他 / selling_points [无痕,支撑,舒适]；latency 6335ms。

服务级链路（真实 items → 男裤模板）：
- 标题：`Men's Boxer Briefs — Breathable, No Digging, U-Convex Pouch`
- 尺码表：`Size/Waist/Hip`，默认 S 70–74 / 88–92；CSV 表头 `size,waist_cm,hip_cm`
- 禁词扫描（bra/women/panty/underbust/bust/pants/trousers）为空
- 合规 85 分，仅 `COMPOSITION high`（真实面料识别为“其他”，无百分比，属预期人工补充项）

证据（已生成）：
- `docs/evidence/men-panty/IMG_4743-detail.png`
- `docs/evidence/men-panty/IMG_4744-detail.png`
- `docs/evidence/men-panty/IMG_4743-listing.json`
- `docs/evidence/men-panty/IMG_4744-listing.json`

> 注意：最后把 `_men_bullets` 的 `craft.capitalize()` 改成保留 `3D` 大小写后，**尚未重新生成上面两张 detail 证据**；重跑一次生成脚本即可。

## 二、未完成

1. **全量 pytest**：未跑；预计需确认女裤/文胸/识别/导出无回归。
2. **checkpoint 之后的收尾报告**：`docs/男裤-后端.md` 尚未写（本文件只是暂停 checkpoint）。
3. **证据重生成**：`_men_bullets` 3D 大小写修复后，重新生成 4743/4744 detail PNG。
4. **真实 API HTTP 全链路**：目前真实图走的是 recognition + service 链路；六步 HTTP 200 由 mock 测试覆盖；如需“真实图 HTTP E2E”，需另起干净 DB/临时商品并清理。
5. **提交**：未 commit，按 captain 要求保持工作区。

## 三、改动文件（git status）

已修改（13）：
- `apps/api/app/models.py`
- `apps/api/app/routes.py`
- `apps/api/app/schemas.py`
- `apps/api/app/services/annotation.py`
- `apps/api/app/services/compliance.py`
- `apps/api/app/services/compliance_llm.py`
- `apps/api/app/services/content.py`
- `apps/api/app/services/detail_page.py`
- `apps/api/app/services/export.py`
- `apps/api/app/services/image_set.py`
- `apps/api/app/services/llm.py`
- `apps/api/app/services/recognition.py`
- `apps/api/app/services/retrieval.py`

新增（1）：
- `apps/api/tests/test_men_panty.py`

运行时未跟踪/未入库：
- `apps/api/data/uploads/men-4733-real.jpeg`
- `apps/api/data/uploads/men-4744-real.jpeg`

## 四、下一步从哪继续

1. 先跑全量：
   ```bash
   cd apps/api && uv run pytest -q
   ```
2. 若通过，重生成证据（不重新调 Qwen，读现有 listing JSON）：
   ```bash
   cd apps/api && CONTENT_MODE=template uv run python - <<'PY'
   # 读 docs/evidence/men-panty/*-listing.json 的 recognition.items
   # 重建 Product(garment_type="men_panty") → build_listing → build_detail_page
   # 写回 *-detail.png
   PY
   ```
3. 写 `docs/男裤-后端.md`：字段契约、两图真实识别 JSON、六步命令/响应、证据路径、已知限制（真实面料“其他”需人工补成分）。
4. 更新 task t55 completed（attempt `4afef91f-1a31-41f6-bdd4-7916bf488f5c`）并给 captain 发报告。
5. 可选：真实图 HTTP E2E（临时商品，跑完删除）。

## 五、已知限制/风险

- 男裤版型 MVP 只覆盖平角/三角/运动/宽松；不覆盖压缩裤、泳裤、功能内裤细类。
- 真实识别对面料成分只能给“其他”，合规 COMPOSITION 需人工补百分比。
- 男模图复用 lower-body 3 角度；不生成正面全身，避免头部/性别漂移。
- 2D composite 仍仅女裤；男裤未接。
