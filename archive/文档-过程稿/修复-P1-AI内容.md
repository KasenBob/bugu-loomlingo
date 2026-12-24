# P1-AI 内容修复：翻译不再伪装成功、中文原稿真正成为外语底稿、中低腰模板不再写死高腰、mock 属性兜底

范围：只改 AI 内容生成/翻译/模板链路与对应测试，不改生图、合规规则 JSON、导出结构、前端主流程。
目标：修掉审计中“看起来成功但逻辑错”的四处问题，不引入新架构。

## 1. 翻译源文不含中文时不再“原样返回 + model=local”

**问题**：`apps/api/app/services/llm.py` 的 `translate_text` 旧逻辑在“源文里没有中文”时直接原样返回并标 `local`。例如把英文 `Nylon 82% / Spandex 18%` 翻成印尼文/泰文，接口返回原文且 `mock=True`，前端会显示成功但实际没翻译；把英文翻成中文反而会真调 LLM。

**修复**：
- 本地直通只保留两种明确场景：空文本 → `("", "local")`；目标语言是中文且源文以中文为主 → 原样返回 `local`（中文回中文无需模型）。
- 其他情况（包括源文不含中文、目标为 `en/id/th`）一律调用 DeepSeek；LLM 重试一次仍失败抛 `CopyGenerationError("翻译失败：…")`，单条 `/translate` 转 502。
- 结果校验从仅 `en/id` 扩到 `en/id/th`：外语译文里仍含中文直接报错，不再静默成功。
- 同步更新 `translate_text` 中文 docstring 与提示词注释，说明“为什么不能再本地直通”。

**显式失败/降级标记**：
- 单条 `/translate`：`model=="local"` 才 `mock=True`；模型失败返回 502，不会回落到“原文冒充译文”。
- 批量 `/translate/batch`：`model` 不再固定写 `"batch"`，而是按子项真实模型汇总（有模型成功则取模型名，否则 `"local"`）；`mock = 没用到真实模型`；`failed` 统计抛错或空译文的条数。批内一条失败不影响其他条，但前端能通过 `failed/model/mock` 看清降级情况。

**改动文件**：`apps/api/app/services/llm.py`、`apps/api/app/routes.py`（`translate_batch`）、`apps/api/tests/test_translate.py`。

## 2. 中文原稿成为外语生成的真正底稿，并避免重复烧中文 LLM

**问题**：路由层先生成中文原稿（保存为 `language="zh"` 的 Generation），但 `generate_listing` 丢弃了 zh 记录，调用 `build_listing` 时没把中文稿传进去；`llm.generate_copy` 提示词里也完全没有中文基准。结果外文仍按英文提示词直接改写，中文原稿只是“存了一份没人用”，重复生成还会每次重跑 3 个平台的中文 LLM。

**修复**：
- `llm._prompt` / `generate_copy` 新增可选 `zh_content`：存在时在提示词中加入【中文原稿（唯一事实与术语基准）】区块，要求外文为中文原稿的翻译/改写，不得增删卖点、数字、尺码、成分，不得补认证/销量/功效，关键词按目标语言搜索习惯翻译，且外语结果不得含中文。只透传 `title/bullets/description/keywords` 中真实存在的字段。
- `content.build_listing` 新增 `zh_content` 参数并透传给 `generate_copy`（模板分支不使用该参数，无 Key/模板模式行为不变）。
- `routes._create_generation` 新增 `zh_content` 参数；`generate_listing` 把 `_create_chinese_original` 返回的中文稿 content 副本传给目标语言生成；批量生成在主线程先为 3 个平台各建/复用中文原稿，存入 `zh_content_by_platform`，再在 9 个外文 worker 里按平台传入。
- 中文原稿复用：`_create_chinese_original(..., force=False)` 先查同商品、同平台、同版本的最新 zh 行；若 `facts_hash` 等于当前商品事实、content 非空且 `mock` 不为 True（LLM 成功稿），直接复用，避免重复调用；`force=True` 才强制重建。未确认旧稿仍按原规则被新稿替换，已确认旧稿仍保留。
- 外文复用（批量 `force=False`）增加事实一致性要求：只有 `facts_hash` 为当前值（或历史未填）时才复用，避免复用已过期内容。

**成本影响**：单条重复生成外语时，中文原稿从“每次都重跑”变成“同事实复用”，省掉一次中文 LLM 调用；批量首次仍是 3 平台 × (1 中文 + 3 外语) = 12 条，但 9 条外文现在都引用中文原稿，术语和卖点一致；强制重跑时才重建中文。

**改动文件**：`apps/api/app/services/llm.py`、`apps/api/app/services/content.py`、`apps/api/app/routes.py`、`apps/api/tests/test_generation_zh.py`。

## 3. 女裤模板腰型跟随 `waist_type`，中腰/低腰不再写死高腰

**问题**：`_women_titles` 中英/印尼/泰四语的三个版本硬编码高腰（`High-Waist` / `High Waist` / `เอวสูง`）；`_women_description` 的 zh 分支查 `WAIST_TYPE["高腰"].get("zh", "高腰")` 永远回落成“高腰”；`_women_bullets` 的卖点首句和 `_women_keywords` 也写死高腰。识别出中腰/低腰时，文案呈现的是高腰事实，属于“看起来成功但内容错”。

**修复**：
- `_women_titles`：从 `product.attributes.items.waist_type` 取值并映射到四语（`en: high/mid/low waist`、`id: pinggang tinggi/sedang/rendah`、`th: เอวสูง/เอวกลาง/เอวต่ำ`、`zh` 用原始中文腰型），stable/social/promo 三版标题全部动态生成；未知腰型回落高腰，兼容旧数据。
- `_women_description`：zh 直接用识别出的中文腰型，其他语言用 `WAIST_TYPE` 映射；修复 zh 永远回落到高腰的问题。
- `_women_bullets`：social 版首句中的腰型改为动态值。
- `_women_keywords`：新增 `product` 参数，关键词按腰型生成（`{腰型}内裤`、`celana wanita pinggang …`、`กางเกงสตรีเอว…`、`mid waist panty` 等）；`_keywords` 透传 product。
- 非女裤分支、男裤/文胸模板完全不动。

**改动文件**：`apps/api/app/services/content.py`、`apps/api/tests/test_women_panty.py`。

## 4. mock 属性生成/导出兜底（409），演示模式需显式开关

**问题**：`VISION_MODE=mock` 或识别失败回落产生的属性带 `attributes.mock=true`，但只有“确认属性”接口有 409 拦截；生成/导出闸门没有检查，历史数据或脚本绕过确认后，会用演示属性生成并导出看似真实的文案/套图。

**修复**：
- `workflow.py` 新增 `mock_attributes_error(product)`：当 `attributes.mock is True` 且 `settings.allow_mock_confirm` 为 False 时返回中文原因，否则 None。
- `generation_ready_error` 在识别检查后调用该函数，所有生成入口（单条/批量）统一返回 409。
- `routes.require_generation_ready`（确认、套图、AI 模特图、导出共用闸门）开头调用该函数并转 409，补上导出兜底。
- `ALLOW_MOCK_CONFIRM=true`（离线演示显式开启）时行为保持不变；测试里 conftest 原有设置为 true，因此旧用例不受影响。

**改动文件**：`apps/api/app/services/workflow.py`、`apps/api/app/routes.py`、`apps/api/tests/test_generation_zh.py`。

## 测试与验证

- 新增/更新测试：
  - `tests/test_translate.py`：中文直通保留；非中文源文必须调 LLM；无 Key 显式抛错；th 输出含中文报错；批量 `model/mock/failed` 真实汇总。
  - `tests/test_generation_zh.py`：外文生成把 zh_content 传给 build_listing；重复生成复用新鲜中文稿（zh 构建仅 1 次，en 2 次）；mock 属性在 `ALLOW_MOCK_CONFIRM=false` 时生成返回 409，显式允许后 201。
  - `tests/test_women_panty.py`：中腰/低腰在 zh/en/id/th 三版文案与关键词中不再出现高腰字样，并出现对应腰型词。
- 全量测试：`TEST_DATABASE_URL=postgresql+psycopg://bugu:bugu_dev@127.0.0.1:5432/bugu_ai_t116_test uv run pytest -q` → **275 passed**（原 267 + 新增 8）。
- 未改动：生图服务、合规规则 JSON、导出 ZIP 结构、前端与数据库迁移；无新增依赖。

## 已知边界/说明

1. 翻译失败仍走“单条 502 / 批量 failed”的显式失败语义，没有本地伪译文兜底；离线演示如需翻译需配置 DeepSeek Key。
2. 中文原稿复用以 `facts_hash` 一致且 `content.mock` 非 true 为前提：模板/降级稿不会被外文当作基准复用，下一次生成会重建（模板模式无 LLM 成本）。
3. 模板标题里英文 social 版腰型仍保留原有 `waist.title()` 风格（`Mid Waist` 空格），其余标题为 `Mid-Waist`；两种写法都来自同一腰型映射，不影响搜索关键词（关键词用 lower 形式）。
4. mock 兜底只拦截 `attributes.mock=true`；识别成功但置信度低的情况仍由现有确认流程和前端提示处理。
