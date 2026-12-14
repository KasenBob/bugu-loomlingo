# P2-1 / P2-4：女裤标题去 Pants、Other 中性化

## 结论

只修文案层，不改六步流程、接口字段、图片/长图/导出结构：

1. **女裤标题按内裤品类出词**：英文 `Brief/Panty/Thong`，中文
   `三角裤/平角内裤/丁字裤/内裤`；不再出现 `Pants/Trousers/女裤/长裤/直筒裤`。
2. **`其他` 不再裸输出**：`craft/gusset` 为 `其他/Other` 时，listing 输出
   “finish/gusset as per care label”，长图/套图输出 “See care label / 以洗标为准”，
   不虚构具体工艺。
3. **生产模式也兜底**：DeepSeek 返回的整份文案若含外裤词、文胸词或 `Other/其他`
   占位，直接回落女裤模板，避免模型绕过模板约束。

## 问题来源

t32/t39 真实验收里出现过：

- 女裤英文标题被模型写成 `Straight Suit Pants, Women's Work Trousers`；
- 中文标题/描述仍用“高腰直筒女裤”“裤型”，容易被平台归到外裤；
- `craft/gusset=其他` 时，`CRAFT_W/GUSSET` 没有该 key，回落到裸 `其他`；
- 长图 `ATTR_I18N["其他"]` 也直接输出 `Other`。

这些词不影响接口，但会影响类目、搜索和消费者理解，因此单独做 P2。

## 改动

### 1. 女裤标题

`apps/api/app/services/content.py::_women_titles`

- 英文：按 `fit` 选 `Thong / Brief / Panty`，标题不再拼 `Pants/Trousers`；
- 中文：新增 `noun_zh`，按 `fit` 选 `丁字裤 / 平角内裤 / 三角裤 / 内裤`，
  三版标题都改为“高腰 + 内裤词”，不再出现“女裤/直筒裤/长裤”；
- 印尼/泰文标题原本就是 `Celana Dalam / กางเกงใน`（内裤），保持不变。
- 男裤未新增 `garment_type`；模板的英文名词映射预留了后续扩展位
  （男裤可加 `Trunks / Boxer Briefs`，当前不启用，避免误伤女裤）。

### 2. Other 中性化

`content.py`：

- `CRAFT_W["其他"]`：
  - en `finish as per care label`
  - zh `其他工艺，以洗标为准`
  - id `finish sesuai label perawatan`
  - th `งานตัดเย็บตามป้ายดูแล`
- `GUSSET["其他"]`：
  - en `gusset as per care label`
  - zh `其他裆布，以洗标为准`
  - id `gusset sesuai label perawatan`
  - th `เป้าตามป้ายดูแล`
- `Other/other/OTHER` 统一归一成 `其他` 再查表；
- 中文描述改为“高腰内裤…版型利落”，不再写“女裤/裤型”；
- 中文关键词改为“高腰内裤/无痕内裤/通勤内裤…”等内裤词。

`detail_page.py`：

- `ATTR_I18N["其他"]` 改为 `See care label / Lihat label perawatan / ดูป้ายดูแล`；
- `_localized("其他"/"Other")` 在 zh 也返回“以洗标为准”，
  长图与套图材质卡复用同一出口。

### 3. 生产 LLM 兜底

`content.py::build_listing` 的女裤 guard 增加：

- `_contains_pants_terms`：`pants/trousers/女裤/长裤/直筒裤`；
- `_contains_other_placeholder`：`Other/其他`；
- 命中任一词与原有 `contains_bra_terms` 一样，整份回落 `_template_listing`，
  `fallback_reason` 记录“含文胸/外裤/Other 占位词”。

这样即使模型不听话，第 3 步也不会把 Pants/Other 写进可确认文案。

## 测试

新增/更新 `apps/api/tests/test_women_panty.py`：

- `test_women_titles_avoid_pants_terms_and_other_is_neutral`
  - 三种 variant 英文标题都不含 `pants/trousers`；
  - 中文标题不含 `女裤/长裤/直筒裤`，含“内裤”；
  - `craft=其他/gusset=Other` 时 listing 的 title/bullets/description 不含 `Other`，
    含 `care label`；
  - `_localized("其他","en") == "See care label"`、zh 为“以洗标为准”。
- `test_women_llm_pants_or_other_falls_back_to_template`
  - mock DeepSeek 返回 `Pants/Trousers/Other`，断言 `mock=True`、
    `fallback_reason` 含“外裤/Other”、最终文案无这些词。
- 旧 `test_women_default_size_chart_matches_frontend_and_sources_skip_bra`
  的 `_localized("其他","en") == "Other"` 更新为新契约 `"See care label"`。
- 文胸 `test_bra_listing_still_uses_cup_and_underbust` 保持通过。

## 验证

```bash
cd apps/api
uv run pytest -q
# 161 passed, 2 warnings in 26.54s
```

未改接口、尺码、生成/导出结构；4733/4734 的合成链路不受影响。

## 限制

- 女裤 `fit` 仍允许“直筒”字段（后端识别/历史数据可能给），标题会落 `Panty/内裤`，
  但描述不再写“直筒裤”；若要彻底去掉“直筒”选项，需要改标注字段枚举，属于数据迁移，
  不在本次 P2 范围。
- 男裤 `Trunks/Boxer Briefs` 仅预留命名，不新增品类分支。
