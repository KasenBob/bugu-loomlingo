# AI 与服务层教学注释报告（t3）

> **计数更新（t53）**：t51/t52 清理后全量测试为 **165 passed**（见 `apps/api/README.md`）；
> 下文“97 passed”是本文写作时的记录，保留作历史证据。

目标：给 `apps/api/app/services/**`、`app/eval/**`、`app/knowledge/**` 补中文教学注释，
让学生能按模块读懂「识别 → 文案 → 合规 → 检索 → 图片 → 导出」这条链路，且**不改变任何业务行为**。

## 一、改了什么

每个文件顶部是一段中文文件头，固定回答五个问题：**输入、输出、外部 API、失败回退、在六步流程中的位置**；
函数/常量上方用 `#` 注释解释「为什么这么做」，而不是复述代码在做什么。

| 文件 | 新增行 | 教学重点 |
| --- | ---: | --- |
| `services/recognition.py` | +50（含文件头替换） | Qwen-VL 识别：提示词 10 条规则的来历、data URL 预处理、JSON 容错解析、两次重试 + mock 回退 |
| `services/llm.py` | +61 | DeepSeek 文案：事实清单、6 条硬性规则、`json_object` 兼容降级、翻译"本地短路"省钱、合规改写只动一条 |
| `services/content.py` | +56 | 模板优先 + 模型增强的两段式生成；三版本人设与评分；离线翻译词典与默认尺码表 |
| `services/compliance.py` | +35 | 规则引擎：8 项检查、`100-6×warn-15×high` 评分、"lift" 同句判定避免误杀 |
| `services/compliance_llm.py` | +41 | 双轨合规：LLM 软判断 + 本地硬拦截 + 缺项用规则补齐 + `-fallback` 版本标记 |
| `services/retrieval.py` | +25 | pgvector 余弦检索：查询串构造、limit 夹取、`1-distance` 夹到 0~1 |
| `services/embeddings.py` | +23 | 哈希向量：hashing trick、带符号累加、中文 bigram、L2 归一化 |
| `services/detail_page.py` | +42 | 详情长图：1200 宽版式、字体回退、中/泰按字符断行、先建大画布再裁剪 |
| `services/image_set.py` | +38 | 五张套图：主图/卖点/材质/尺码/场景，固定顺序即上传顺序 |
| `services/long_image.py` | +18 | 多图竖向拼接：坏图跳过、总高预计算 |
| `services/export.py` | +42 | 导出 ZIP：报告 Markdown/CSV（`utf-8-sig`）、场景合成图、上传指南、manifest |
| `services/image_edit.py` | +39 | 百炼生图：异步任务创建→轮询→下载、60s/30s 超时、"只换背景不换商品"约束 |
| `services/annotation.py` | +29 | 标注服务：8 字段唯一来源、进度/校验、历史行认领、reviewed JSONL 导出 |
| `services/workflow.py` | +36（含文件头替换） | 六步派生：无新表、悬空 active 视为无效、合规必须 100 分才解锁下一步 |
| `eval/service.py` | +16 | 评测产物读取：必需/可选文件、`lru_cache`、红队拦截率换算 |
| `knowledge/seed_data.py` | +15 | 知识库种子：三段式内容（事实/表达/红线）与"示例"标注 |
| `services/__init__.py`、`knowledge/__init__.py` | +2 | 包级一句话说明 |

合计 **+568 / −18**：删掉的 18 行全部是被替换的英文模块 docstring，没有一行代码被改。

## 二、六步流程与模块的对应关系

```
第1步 上传并识别   recognition.recognize()      ── Qwen-VL 或 mock
第2步 确认属性     annotation.ANNOTATION_FIELDS ── 与识别共用同一套 8 字段
第3步 生成内容     content.build_listing()      ── 模板兜底 + llm.generate_copy()
                   retrieval.search_knowledge() ── 哈希向量 + pgvector
第4步 合规检查     compliance_llm.assess_compliance()
                   compliance.check_listing()   ── LLM 失败时的规则兜底
第5步 文案确认     workflow.build_product_workflow() 派生解锁条件
第6步 套图与导出   image_set / detail_page / long_image / image_edit / export
```

`workflow.build_product_workflow()` 是贯穿六步的"状态机"：它不新增表，而是用
`products.status`、`generations`、`product_images` 现算每一步是否完成；
后端各写接口的 409 中文原因、前端进度条、导出按钮都读它。

## 三、几个值得讲给学生的设计点

### 1. 为什么"识别失败"也要返回一份结果
`recognition.recognize()` 把 Qwen 的异常全部收口为 `fallback_reason`，再返回 `MOCK_ITEMS`。
教学点：**流程的可用性优先于模型的真实性**——学生没配 Key 也能走完六步；
但 `mock=True` 会一路传到前端横幅，不会让人误以为是真识别。

### 2. 提示词里的规则都对应一次真实误判
`_build_prompt` 的 10 条规则不是拍脑袋写的：
杯型只能写覆盖范围（否则模型写"聚拢"变成功效宣称）、
肩带可拆卸必须看到挂钩、没有洗标就填"其他"、`evidence` 限 6–12 字……
每条都能在 `compliance.py` 的检查项里找到对应风险。

### 3. 合规为什么要"双轨"
- `compliance.py`：纯正则，无网络、可单测、可做红队回归；
- `compliance_llm.py`：理解改写和外语，但会漂移。

因此 `_finish()` 里医疗/绝对化词由本地正则**硬提升为 high**，不把"能不能说"交给模型；
LLM 调用失败时回退规则引擎，并把 `rules_version` 加 `-fallback` 后缀留痕。

### 4. 哈希向量不是"假检索"
`embeddings.embed_text()` 用 `blake2b` 做带符号 hashing trick，再 L2 归一化：
同一文本永远得到同一向量，所以 `pgvector` 的余弦检索、`score`、`sources` 卡片都是真跑出来的。
局限也写在注释里：**只认字面重合，没有语义**；换 `bge-m3` 时维度 1536 和表结构都不用变。

### 5. 图片链路的共同约束
- 字体：泰文/中文各自候选，找不到就 `load_default(size)`，宁可字丑不可 500；
- 图片：`/media/` 前缀 → `storage_dir`，绝对路径必须 `is_file()`；http 图不下载；
- 详情页：先建 1200×4200 画布再 `crop`，比"先测高再画"少一轮排版；
- 生图：`generate_background` 是异步任务（创建→2s 轮询→下载），失败只影响这一张。

### 6. 导出 ZIP 的"人因"设计
`_upload_guide()` 写死了 9 步上传顺序和三个平台后台入口，`manifest.json` 记录文件清单。
教学点：交付物不是"一个压缩包"，而是**卖家拿到后知道下一步做什么**。

## 四、验证

1. **行为不变（AST 级证明）**：对 18 个文件逐一对比 `git HEAD` 版本与工作区版本，
   去掉模块级字符串表达式（docstring/文件头）后 `ast.dump` 完全相等：

   ```
   [SAME] services/annotation.py … [SAME] knowledge/seed_data.py
   18/18 文件 AST 一致
   ```

2. **测试**：使用独立测试库（避免与其他并行任务抢同一个 `bugu_test`）：

   ```bash
   cd apps/api
   TEST_DATABASE_URL='postgresql+psycopg://bugu:bugu_dev@127.0.0.1:5432/bugu_ai_t3_test' \
     uv run pytest -q
   # 97 passed, 2 warnings in 15.65s
   ```

3. **diff 仅注释/docstring**：`git diff --numstat -- apps/api` 删除行共 18 行，
   全部是 5 个被替换的英文模块 docstring；新增行全部以 `#` 或 `"""` 开头。

4. **lint 无新增问题**：`uv run ruff check app/services app/eval app/knowledge` 的 2 条
   （`image_edit.py` 未使用的 `pathlib.Path`、`llm.py` 的 `BLE001`）在 HEAD 上同样存在，
   本次未新增。

## 五、建议的阅读路线

1. `workflow.py` —— 先看六步状态机，知道整个产品怎么串起来；
2. `recognition.py` → `annotation.py` —— 数据从哪来、怎么人工修；
3. `retrieval.py` + `embeddings.py` → `llm.py` + `content.py` —— 文案怎么"有依据地"写出来；
4. `compliance.py` → `compliance_llm.py` —— 为什么要有两条轨道；
5. `detail_page.py` → `image_set.py` → `export.py` —— 图片与 ZIP 怎么落成可上传的物料；
6. `eval/service.py`、`knowledge/seed_data.py` —— 离线指标与知识语料。
