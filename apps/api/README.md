# 布谷织译 API 后端

FastAPI + SQLAlchemy 2 + PostgreSQL 16(pgvector) 后端，提供样衣六步流程、标注、语料/KG、导出、评测与用户管理接口。前端在 `apps/web`，总入口见根 [`README.md`](../../README.md)。

## 1. 模块地图

```text
app/
  main.py          FastAPI 应用、lifespan、健康/就绪检查、挂载 4 个 router
  config.py        .env / 环境变量配置
  db.py            Engine/SessionLocal/Base、get_db、init_db、check_db
  models.py        8 张 ORM 表（users/products/generations/product_images/
                   compliance_manual_reviews/knowledge_chunks/annotations/kg_text_samples）
  schemas.py       请求/响应 Pydantic 契约
  auth.py          密码哈希、JWT、get_current_user/require_roles/ensure_admin
  auth_routes.py   auth_router（注册/登录/登出/me）+ users_router（用户管理，仅 admin）
  routes.py        主业务路由（样衣/图片/生成/合规/导出/标注/评测/检索）
  kg_text_routes.py 语料/KG 路由（含教师生成入口与训练包导出）
services/
  workflow.py        六步工作流、阻塞原因、生成就绪判断
  recognition.py     视觉识别（mock/qwen）
  content.py/llm.py  文案生成（DeepSeek/模板降级）；llm::_facts/_prompt
  compliance.py      本地合规规则与兜底校准（8 条）
  compliance_llm.py  LLM 合规判定（8 条规则、RULES_VERSION、归一化）
  platform_rules.py  TikTok 参考规则（JSON 27 条、自动证据、人工确认/撤销/驳回）
  export.py          导出 manifest/报告/素材包
  image_set.py/model_edit.py/image_normalize.py/long_image.py/detail_page.py/media.py
                     图片规范化、套图、AI 模特/多图编辑、长图与详情图、媒体落盘
  annotation.py      标注字段、词条校验、统计辅助
  kg_text.py/kg_teacher.py  语料校验/来源规则、教师合成 3 风格
  retrieval.py/embeddings.py  知识检索与嵌入
  auto_evidence.py   商品自动证据汇总
migrations/          SQL 迁移 001..010（新库由 init_db 建表；旧库按变更执行对应 SQL）
scripts/             init_db、build_eval、eval_compliance、eval_rag、seed_knowledge、kg/*
tests/               24 个 pytest 测试文件（独立 _test 库）
```

4 个 router 均在 `main.py` 挂载：`router`、`auth_router`、`users_router`、`kg_text_router`；统一前缀 `/api/v1`（用户管理/认证在 `/api/v1/auth`、`/api/v1/users`）。

## 2. 本地启动

```bash
# 仓库根目录
cp .env.example .env
docker compose up -d

cd apps/api
uv sync
uv run python -m scripts.init_db       # 建扩展/表、确保首个 admin（不替代迁移）
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- 文档：http://127.0.0.1:8000/docs
- 健康：`/api/v1/health`；就绪：`/api/v1/readyz`（检查 DB/关键依赖）
- 环境变量见 `.env.example`（根）与 `app/config.py`；模型相关：`VISION_MODE=mock|qwen`、`CONTENT_MODE=auto`、`DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY` 等。
- 上传目录默认 `apps/api/data/uploads`（`STORAGE_DIR` 可改，向后端提供 `/media/...` 访问）。
- **旧库升级**：`init_db` 只做创建与幂等 DDL（补列/索引/外键）；结构变更请按版本执行 `migrations/00X_*.sql`：
  ```bash
  docker compose exec -T db psql -U bugu -d bugu < apps/api/migrations/008_add_kg_text_samples.sql
  ```
  （实际文件名以 `migrations/` 目录为准；生产按最新部署记录执行。）

## 3. 测试

```bash
cd apps/api
uv run pytest -q
uv run ruff check --select F,E9,I app scripts tests
```

- 测试需要可连接的 PostgreSQL（含 pgvector）。默认使用当前库名追加 `_test` 的独立测试库（库名必须以 `_test` 结尾，自动创建/重建）；可用 `TEST_DATABASE_URL` 显式覆盖。
- 2026-12-24 t170 清理后记录：`322 passed, 2 warnings`；ruff（F/E9/I）All checks passed。测试数字随代码增长，以实际输出为准。
- 需要数据库的用例在库不可达时可能跳过；不要把 skip 当通过。最近新增：`test_origin_generation.py`（原产地进入生成提示/事实）、`test_kg_teacher_corpus.py`、`test_men_panty.py` 等。

## 4. 六步流程与 services 对应

| 步骤 | 主要路由（前缀 `/api/v1`） | 服务 |
|---|---|---|
| 1 上传与识别 | `POST /uploads`、`POST /products`、`PATCH /products/{id}/attributes`、`POST /products/{id}/recognize` | `media.py`、`recognition.py` |
| 2 属性/尺码确认 | `PATCH /size-chart`、`POST /confirm`、`GET /workflow`、`PATCH /active-generation` | `workflow.py`、`routes.py` 守卫 |
| 3 生成内容 | `POST /products/{id}/generate`、`POST /products/{id}/generations/batch`、`PATCH /generations/{id}/content` | `content.py`、`llm.py` |
| 4 合规检查 | `POST /generations/{id}/compliance`、`.../compliance/commit`、`.../compliance/{rule_id}`、`.../suggest`、`manual-reviews*` | `compliance.py`、`compliance_llm.py`、`platform_rules.py` |
| 5 文案确认 | `POST /generations/{id}/confirm` | `routes.py` + 工作流守卫 |
| 6 套图与导出 | `POST /products/{id}/image-set/generate`、`model-image/*`、`GET /long-image.png`、`GET /images/export`、`POST /generations/{id}/export` | `image_set.py`、`model_edit.py`、`export.py`、`long_image.py` |

实现要点：

- `require_generation_ready`：任一生成/确认/导出动作前依次检查 `active_generation`、内容/属性是否过期、确认时间、合规快照与当前内容哈希一致、通用合规没有 `high`。属性/尺码/文案改动会调用 `_invalidate_generation_content` 清空确认与合规快照，必须重新生成/检查/确认。
- 合规 2.0：8 条通用规则固定（`COMPOSITION/SIZE_CHART/ORIGIN/IMAGE/CLAIM_EFFICACY/ABSOLUTE/PROMO/IP`）；`high` 阻断，`warn` 仅提示并随导出写入 warnings/manifest。TikTok 平台规则（27 条）为参考层，失败不阻断导出；人工确认/撤销/驳回只影响参考状态。
- 图片：单款最多 20 张；批量/并发图片生成有容量与失败保护（不破坏旧图）；`GET /generations/{id}/detail-page.png` 保留兼容。
- 列表接口只接受 `limit`（默认 200，取数时 1–500），无 `offset`；前端在返回结果内分页。
- 标注：独立 `dataset_type=annotation` 数据集；`GET /annotations/fields?garment_type=bra|women_panty|men_panty` 下发字段与词条；保存/提交校验必填与选项；复核仅 reviewer/admin 且不能自审。
- 语料：来源必须为已复核标注（`annotation` 数据集）；教师生成 3 风格为草稿；语料复核通过才进入训练包导出（按 `product_id` 稳定 train/dev/test）。
- 生成/识别/合规/教师均可能降级或失败，接口返回明确错误；不要假定 AI 成功。

## 5. 请求处理约定

- 鉴权：登录返回 JWT（同时写 HttpOnly cookie）；写接口必须登录；未登录 `401`，角色不足 `403`，资源不存在 `404`，状态/校验错误 `409/422`（按路由）。管理员/复核员/普通用户界面限制不等于后端权限，权限必须写在后端。
- 事务：`get_db` 只负责关闭 Session；路由完成全部校验后显式 `commit`，失败回滚。批量生成每线程独立 Session、互不共享事务。
- 幂等/状态：生成记录通过 `active_generation_id` 选当前版本；合规快照通过 `compliance_content_hash` 绑定内容；确认/导出都走同一守卫。不要绕过 `require_generation_ready` 直接导出。
- 导出：`POST /generations/{id}/export` 返回 ZIP（manifest 含 warnings、`reference_only`/平台参考字段）；成功响应头有 `X-Compliance-Warning-Count` 等。通用 `high` 阻断导出。
- 文件/安全：上传使用 `services/media.py` 规范化与路径 containment；不要直接信任用户文件名路径。

## 6. 常用脚本

```bash
cd apps/api
uv run python -m scripts.init_db          # 建扩展/表 + 确保 admin（不自动迁移旧表）
uv run python scripts/seed_knowledge.py  # 本地知识库种子
uv run python scripts/build_eval.py      # 构建评测结果（eval/results.json）
uv run python scripts/kg/...             # KG 三元组/标注/训练数据构建（见 scripts/kg/）
```

模型/KG 数据文档在 `docs/知识图谱/model/`；规则 JSON 在 `docs/平台规则/tiktok.rules.json`（代码引用，勿移动）。脚本会读取 `docs/交付文档/` 下部分 JSONL/证据，勿移动这些目录。

## 7. 延伸阅读

- 根 [`README.md`](../../README.md)、[`docs/README.md`](../../docs/README.md)
- [`docs/系统功能设计.md`](../../docs/系统功能设计.md)、[`docs/代码阅读指南.md`](../../docs/代码阅读指南.md)
- 合规 2.0：[`docs/合规2.0-后端.md`](../../docs/合规2.0-后端.md)、[`docs/合规2.0-导出一致性修复.md`](../../docs/合规2.0-导出一致性修复.md)
- 标注/语料：[`docs/标注规范/学生标注与语料简明教程.md`](../../docs/标注规范/学生标注与语料简明教程.md)、[`docs/知识图谱/ontology.md`](../../docs/知识图谱/ontology.md)
- 生产部署：[`docs/生产部署/`](../../docs/生产部署/) 最新记录、[`deploy/README.md`](../../deploy/README.md)
- 当前文档清理：[`docs/清理-审计.md`](../../docs/清理-审计.md)、[`docs/清理-验收-材料.md`](../../docs/清理-验收-材料.md)
